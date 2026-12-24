import { DurableObject } from "cloudflare:workers";

const PORT = 8000;
const IDLE_TIMEOUT_MS = 3 * 60 * 1000;

export class WorksheetBackend extends DurableObject {
    starting;
    ready = false;

    async fetch(request) {
        const container = this.ctx.container;
        if (!this.ready || !container.running) {
            this.starting ??= this.startAndWait().finally(() => {
                this.starting = undefined;
            });
            try {
                await this.starting;
            } catch {
                console.error("Worksheet backend failed its startup check.");
                return Response.json({ detail: "Backend is starting or unavailable. Please retry." }, { status: 503 });
            }
        }

        const url = new URL(request.url);
        url.protocol = "http:";
        url.host = "container";
        const forwarded = new Request(url, request);
        forwarded.headers.delete("host");
        return container.getTcpPort(PORT).fetch(forwarded);
    }

    async startAndWait() {
        const container = this.ctx.container;
        this.ready = false;
        if (!container.running) {
            if (!/^postgres(?:ql)?:\/\//.test(this.env.DATABASE_URL || "") || !this.env.GCS_SERVICE_ACCOUNT_JSON) {
                throw new Error("PostgreSQL and Firebase credentials are required.");
            }
            container.start({
                image: container.images.base,
                instance: "basic",
                enableInternet: true,
                env: {
                    DATABASE_URL: this.env.DATABASE_URL,
                    DATABASE_SCHEMA: this.env.DATABASE_SCHEMA,
                    STORAGE_BACKEND: this.env.STORAGE_BACKEND,
                    GCS_BUCKET: this.env.GCS_BUCKET,
                    GOOGLE_CLOUD_PROJECT: this.env.GOOGLE_CLOUD_PROJECT,
                    GCS_SERVICE_ACCOUNT_JSON: this.env.GCS_SERVICE_ACCOUNT_JSON,
                    OBJECT_PREFIX: this.env.OBJECT_PREFIX,
                    CENTER_TIMEZONE: this.env.CENTER_TIMEZONE,
                },
            });
        }
        await container.setInactivityTimeout(IDLE_TIMEOUT_MS);
        const port = container.getTcpPort(PORT);
        const deadline = Date.now() + 60000;
        while (Date.now() < deadline) {
            try {
                const response = await port.fetch("http://container/health", { signal: AbortSignal.timeout(3000) });
                await response.body?.cancel();
                if (response.ok) {
                    this.ready = true;
                    return;
                }
            } catch {
                // Uvicorn may still be initializing the database.
            }
            await scheduler.wait(500);
        }
        throw new Error("Worksheet backend did not become ready.");
    }
}

export default {
    fetch(request, env) {
        return env.BACKEND.getByName("primary").fetch(request);
    },
};
