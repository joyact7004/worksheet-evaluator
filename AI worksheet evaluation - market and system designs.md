# AI worksheet evaluation for Aveti

December 2026 · Market and engineering research

[Open the PowerPoint report](https://chatgpt.com/space/page_6a76efc90c088191a1ca2b815abf7e65)

**Recommended decision.** Run a vendor and two internal baselines on the same photographed pupil answers and supplied worksheet keys across school subjects before selecting a production stack. Use template matching and rules for constrained responses, test a dedicated handwriting reader on prose, and retain the original image for diagrams and exceptions. Buy a service if it passes the same quality and review-time gates for less money.

## Which system should Aveti build?

Each worksheet comes with an answer key. Route each question or subpart by what earns marks. One language worksheet can contain an exact spelling question, a comprehension answer and a picture-labeling exercise.

| School worksheet item | How to use the supplied key | Evidence to keep |
|---|---|---|
| Arithmetic, spelling, grammar | Check the keyed number, spelling or grammatical form. Apply units and tolerances specified in the key. | Preserve the pupil’s original symbols and spelling. |
| Worked maths and science | Award method marks when the key defines them. Accept equivalent methods under the marking policy. | Keep each step and its position on the page. |
| Languages and social studies | Use keyed ideas for comprehension or history. For writing, apply explicit criteria for content, form or language. | Link each mark to words the pupil wrote. Allow age-appropriate paraphrases. |
| Maps, graphs, drawings and art | Compare position, labels or features to the visual key. Route subjective work with unclear criteria to a teacher. | Keep the original image, label positions and connections. |

Run direct image grading and a commercial service against the same answers before choosing.

Register each supplied answer key once per worksheet edition. Map each question and subpart to its answer, maximum marks and explicit scoring instructions. Keep the key away from the handwriting reader and provide it to the scorer. If the key omits information needed to decide a mark, flag the affected item for a teacher. Reuse the approved decision across the class.

Grade and language matter. A primary pupil’s phonetic spelling may demonstrate comprehension while losing a spelling mark on a different question. CBSE’s Class X English marking scheme allows valid answers in a pupil’s own words. [CBSE English marking scheme](https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/EnglishL-MS.pdf)

[AssessPrep](https://www.assessprep.com/features/papermode)  
[Gradescope](https://guides.gradescope.com/hc/en-us/articles/24838908062093-AI-assisted-grading-and-answer-groups)  
[GradeSense](https://gradesense.in/pricing)

## Scope of the market review

Public product and technical evidence reviewed in December 2026.

| Inventory | Coverage | Interpretation |
|---|---|---|
| 50 product offerings | 43 accessible provider pages and seven indexed listings. Includes subject specialists and adjacent tools. | Counts products. Turnitin and Gradescope, for example, are related. |
| 9 GitHub repositories | End-to-end prototypes, a benchmark implementation and reusable scoring or OCR components. | Read repository documentation and file listings. No deployment or performance reproduction. |
| Hugging Face and research | Eight model candidates, three dataset cards, an Odia handwriting corpus and published grading studies. | Model cards document inputs and terms. No named model has been tested on Aveti work. |
| Search boundaries | English and regional-language discovery across India, East Asia, Europe and Brazil. | Public, discoverable offerings only. Offline tenders, regional resellers and new entrants can be missed. |

The appendix names all 50 products. Speaker notes link the supporting pages.



## India has a closer precedent than CBSE

Three examples answer three different questions about operational feasibility.

| Source | What is documented | What Aveti can infer |
|---|---|---|
| CBSE Class XII | Examiners award marks on scanned scripts. The system checks completeness and adds marks. | Digitizing the marking workflow is already worthwhile. |
| Smart Paper in India | A funder reports a handwriting pilot with 300 teachers across 55 government schools. Its much larger deployment concerned multiple-choice grading. | Pilot evidence for handwriting and scale evidence for objective questions have different denominators. |
| GradeSense | Publishes ₹200 for 100 scanned pages and a volume rate as low as ₹1.20 per page. | Use ₹2 per page for an entry-pack comparison, then add teacher time and setup. |

Ask every vendor for accuracy by question type, script, scan quality and level of teacher review.

[CBSE](https://www.cbse.gov.in/cbsenew/documents/FAQ-OSM_18052026.pdf)  
[Smart Paper field report](https://tools-competition.org/smart-paper-ai-handwritten-assessments-scale-india/)  
[GradeSense](https://gradesense.in/pricing)

## What commercial grading workflows reveal

Published workflows can guide product design even when the underlying grader is proprietary.

| Workflow | Examples | Design consequence |
|---|---|---|
| Teacher grades a response group | Gradescope groups eligible fixed-template answers. Graide reuses prior markings. | A group-review screen may save more time than another scoring model. |
| AI proposes criterion marks | AssessPrep uses mark schemes. Acadence links proposed marks to lines of working. Kwilo advertises rubric audit trails. | Store a mark, criterion and link to the original evidence together. |
| Capture is part of the product | CoGrader splits or merges scanned work. Examino uses QR-assisted capture. MarkWell offers physical collection and scanning. | Price the centre operator’s page handling and time spent resolving identity. |
| Two stages are disclosed | Gingo describes OCR before teacher-validated pre-marking. E-Valuate AI describes OCR and generative evaluation. | A split pipeline is commercially plausible. Relative accuracy needs a paired test. |

Published features establish the workflow. Vendor model identities, independent error rates and unit costs often remain undisclosed.

[E-Valuate architecture description](https://evaluate-ai.app/about/)  
[Gradescope](https://guides.gradescope.com/hc/en-us/articles/24838908062093-AI-assisted-grading-and-answer-groups)  
[Inspera Graide](https://www.graide.co.uk/how-it-works)  
[AssessPrep](https://www.assessprep.com/features/papermode)  
[Acadence](https://acadence.net/)  
[Kwilo](https://www.kwilo.ai/solutions/handwritten-answer-sheet-grading/)  
[CoGrader](https://intercom.help/cograder/en/articles/9879780-how-to-import-and-grade-handwritten-essays-with-cograder)  
[Examino](https://examino.ai/en/features/handwritten-grading)  
[MarkWell](https://markwell.co.in/)  
[Gingo](https://www.compilatio.net/produit/gingo/)  
[E-Valuate AI](https://evaluate-ai.app/)

## Eight grading architectures

The first four are useful baselines. Their weaknesses predict where to spend reviewer time.

| Design | Best fit and cost driver | Decisive failure test |
|---|---|---|
| 1   Template and rules | Fixed response boxes, exact quantities, units or equivalents. CPU and template setup dominate. | Erase a tick, skew a page or express 100 cm as 1 m. |
| 2   Teacher-reviewed grouping | Many pupils answer the same short question. Teacher minutes depend on group purity. | Place “conducts” and “does not conduct” in the same batch. |
| 3   Direct image-to-score | One crop plus rubric per inference. Good starting point for diagrams or unfamiliar layouts. | Flip one arrow while preserving labels. Does just the relevant mark change? |
| 4   Reader plus text grader | Reuse transcripts for scoring and appeals. Pay for two stages and any added reviews. | Transcribe without the key, then replace OCR with a verified transcript. |

Compare the same awarded marks on the same pupils, with the same review budget.

[OMRChecker](https://github.com/Udayraj123/OMRChecker)  
[Gradescope](https://guides.gradescope.com/hc/en-us/articles/24838908062093-AI-assisted-grading-and-answer-groups)  
[FERMATpaper](https://aclanthology.org/2025.acl-long.720/)  
[handwritten-grader](https://github.com/Murfing/handwritten-grader)

## Four designs for repeated or difficult items

Each adds a different dependency. Introduce it only when an observed error justifies it.

| Design | When it earns its cost | What to measure |
|---|---|---|
| 5   OCR plus image grader | The writing is dense but spatial relationships matter. The grader sees both representations. | Does adding OCR to the same vision model improve grades enough to pay for the read? |
| 6   Retrieval of teacher examples | A recurring rubric accepts local terminology and multiple valid methods. | Retrieve adjudicated examples from training pupils only. Test unseen chapters separately. |
| 7   Small trained scorer | High volume on stable, recurring criteria. Train an ordinal or criterion classifier on labeled text. | Break-even after labeling and retraining. Monitor per-criterion recall and calibration. |
| 8   Routed grading with abstention | Mixed sheets need rules, text or vision. Escalate one ambiguous case to another reader or a teacher. | Error among accepted items at a fixed coverage, review time and cost per finished sheet. |

Start with designs 1, 3 and 4. Add other routes only if a locked test supports them.

[EvalDesk](https://github.com/GiffyCOOL/evaldesk)  
[Retrieval](https://educationaldatamining.org/EDM2025/proceedings/2025.EDM.short-papers.81/index.html)  
[XLM-RoBERTa base](https://huggingface.co/FacebookAI/xlm-roberta-base)  
[EngSAF](https://huggingface.co/IsmaelMousa/SmolLM2-1.7B-Instruct-EngSaf-645K)

## GitHub implementations expose design choices

Five grading repositories document materially different boundaries between extraction and scoring.

| Repository | Publicly documented path | What to reuse or challenge |
|---|---|---|
| NCVPRIPG-AutoEval | Detect table and cells, crop the last column, apply TrOCR, compare with key. | A strong fixed-layout baseline. Re-test when answers spill outside cells. |
| Murfing / handwritten-grader | Preprocess image, read with TrOCR, score with Gemini, write CSV. | Smallest useful split-model baseline. Add image references and score validation. |
| GiffyCOOL / EvalDesk | Read booklet, map answers, score parts, run contradiction-aware verifier. | Test answer mapping separately. Its assessment data are unavailable for replication. |
| naitik-agarwal / Grade-ops | Vision extraction, language-model grading and teaching-assistant review. | Prototype the review interaction. Measure which flags prevent errors. |
| Mehulgoyal2005 / Exam-sheet-evaluator | Separate OCR service, question mapping, queue worker and override fields. | Borrow job boundaries and structured outputs. Evaluate accuracy independently. |

These are implementation references. The repositories were reviewed, without running their code.

[NCVPRIPG AutoEval](https://github.com/Kash-vi/NCVPRIPG-AutoEval)  
[handwritten-grader](https://github.com/Murfing/handwritten-grader)  
[EvalDesk](https://github.com/GiffyCOOL/evaldesk)  
[Grade-ops](https://github.com/naitik-agarwal/Grade-ops)  
[Exam-sheet-evaluator](https://github.com/Mehulgoyal2005/Exam-sheet-evaluator)

## Four GitHub components narrow the build

Most early engineering work can be isolated and tested without building a complete grader.

| Project | Role | First local acceptance test |
|---|---|---|
| OMRChecker | Template-based optical mark recognition. MIT license. | Score skewed, faint and double-marked answer boxes. Route ambiguous marks to review. |
| PaddleOCR | Document parsing and recognition toolkit. | Measure region recall and reading order on crossed-out and multi-column pages. |
| STACK | Computer algebra assessment in Moodle. GPL-3.0. | Test equivalence for an approved expression after verified transcription. Assess integration terms. |
| ExamHandOCR | Benchmark implementation for long-form handwritten exam transcription. | Report local word or symbol errors alongside benchmark results. OCR scores alone cannot certify marks. |

Pin repository revisions and verify licenses, test data availability and maintenance before adopting code.

[OMRChecker](https://github.com/Udayraj123/OMRChecker)  
[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)  
[STACK](https://github.com/maths/moodle-qtype_stack)  
[ExamHandOCR](https://github.com/FrankDengAI/ExamHandOCR)

## Hugging Face readers worth benchmarking

Measure the rate of errors that change a mark, alongside character error and inference cost.

| Model | Role and terms | Pilot use |
|---|---|---|
| TrOCR-base-handwritten | IAM-fine-tuned, single-line handwriting recognizer. MIT. | English line baseline. Charge the cost of line cropping and reconstruction. |
| Bodhan IndicOCR | Layout model plus 0.8B block reader. Custom terms for some hosted uses. | Test actual Odia or mixed-script samples. Resolve license terms for the intended service. |
| PaddleOCR-VL-1.5 | 0.9B document parsing model. Apache 2.0. | Candidate for dense page layout or tables. Score missed answer regions separately. |
| LightOnOCR-2-1B | 1B document reader. Apache 2.0. | Compact alternative. Measure speed at the resolution needed for pencil strokes. |

Keep the answer key out of the reader prompt. Preserve erasures, uncertain symbols and page coordinates.

[TrOCR base handwritten](https://huggingface.co/microsoft/trocr-base-handwritten)  
[IndicOCR](https://huggingface.co/bodhan-ai/indic-ocr)  
[PaddleOCR-VL-1.5](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.5)  
[LightOnOCR-2-1B](https://huggingface.co/lightonai/LightOnOCR-2-1B)

## Grading models and a hosted control

Benchmark the scoring task independently by giving each text grader the same verified transcripts.

| Candidate | Task | Reason to include it |
|---|---|---|
| Qwen3-8B | Short answers to criterion scores and a supporting span. Apache 2.0. | Open-weight text grader. Measure output length, unit handling and partial credit. |
| Qwen3-VL-8B-Instruct | Crop plus rubric to visual criterion scores. Apache 2.0. | Run the same model with and without OCR to isolate the value of the transcript. |
| XLM-RoBERTa base | Fine-tune a small scoring head for repeated, labeled criteria. | Tests whether a classifier can satisfy the same error limit with lower marginal cost. |
| SmolLM2-1.7B EngSAF checkpoint | Domain-tuned short-answer grader for engineering responses. | Transfer baseline. Examine label meanings before mapping to school worksheet marks. |
| Gemini 3.1 Flash-Lite | Hosted image-to-rubric baseline with usage metering. | Tests whether self-hosted inference has any cost advantage at Aveti’s volume. |

Log model revision, precision, rubric revision, image resolution, billable tokens and teacher overrides.

[Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B)  
[Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct)  
[XLM-RoBERTa base](https://huggingface.co/FacebookAI/xlm-roberta-base)  
[EngSAF](https://huggingface.co/IsmaelMousa/SmolLM2-1.7B-Instruct-EngSaf-645K)  
[Gemini](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite)

## What public benchmarks can establish

Match the experiment to the error you want to detect.

| Evidence | Task and finding | Local test it motivates |
|---|---|---|
| FERMAT, ACL 2025 | 2,244 handwritten solutions with deliberate errors. Best reported correction rate was 77% among the evaluated models. | Localize incorrect steps and diagrams. Error correction and exact grade agreement are distinct metrics. |
| DrawEduMath | Student math drawings paired with descriptions and questions about the work. | Check whether a vision model reads an arrow, label or intermediate method correctly. |
| SemEval student responses | Reference answers and student text for short-answer assessment, including science. | Test contradictions and valid paraphrases with clean text before introducing handwriting. |
| IIIT Odia handwriting | Isolated handwritten words scanned at 600 DPI. | Measure script recognition, then retest on actual children’s phone photos. |
| EDM 2025 retrieval study | Teacher-graded examples improved a science short-answer baseline in the reported setting. | Run retrieval on and off with held-out pupils. Check whether the gain survives a new chapter. |

Use the local lockbox for decisions about marks, review capacity and spend.

[FERMAT](https://huggingface.co/datasets/ai4bharat/FERMAT)  
[FERMATpaper](https://aclanthology.org/2025.acl-long.720/)  
[DrawEduMath](https://huggingface.co/datasets/allenai/DrawEduMath)  
[SemEval student responses](https://huggingface.co/datasets/Atomi/sem_eval_2013_task_7)  
[IIIT](https://ilocr.iiit.ac.in/dataset/21/)  
[Retrieval](https://educationaldatamining.org/EDM2025/proceedings/2025.EDM.short-papers.81/index.html)

## From page capture to an auditable mark

Proposed runtime design for centre uploads, batch grading and teacher review.

1. Register the pupil, worksheet edition and expected pages. Check scan quality and page order.
2. Align the page to the template, crop each answer and retain the original page and coordinates.
3. Dispatch by the rubric’s declared evidence type. Use rules, verbatim transcription plus text scoring, or a vision grader.
4. Validate criterion IDs, evidence, point increments, score bounds and completeness. Flag ambiguous responses.
5. Persist the decision, reviewer override and source revisions before releasing the worksheet.

A changed key triggers a new scoring run. The original crop and prior decision remain available.

Proposed design for Aveti. Use a worksheet-edition registry with expected pages and item coordinates. Write crops to object storage; record the coordinate transform, image revision and parent page. Protect identity mappings by centre. Cache transcription by crop and reader revision, scoring by evidence, rubric and scorer revision. Key jobs by submission, item and input revision. On retry, keep one active decision. Re-open only affected items after a teacher corrects a rubric.

## Three ways to deploy the same grader

Volume, connectivity and data handling can determine which model is affordable.

| Deployment | How the system runs | Choose it when |
|---|---|---|
| Hosted first | Centre queues images. A central worker calls a paid vision API, validates structured scores and writes review tasks. | Traffic is low or bursty. Set limits on retries and record actual image and output tokens. |
| Hybrid | Run page checks, alignment and optical marks locally. Send cropped evidence to a central reader or vision service. | Connections are unreliable or full-page uploads are costly. Keep encrypted pending jobs until acknowledged. |
| Self-hosted | Pool GPU workers by model family and batch crops by resolution. Serve the grader and reader independently. | Measured monthly throughput covers idle GPU time, maintenance and teacher review at the required accuracy. |

Start with a hosted control and CPU preprocessing. Preserve the same rubric and evidence schema across deployments.

## How to tell whether two models beat one

A paired experiment identifies whether handwriting, scoring or routing caused the error.

| Run | Input and output | What the comparison isolates |
|---|---|---|
| A   Direct vision | Pupil crop and rubric to criterion marks | End-to-end image baseline. |
| B / C   Machine / human transcript | Same text grader and rubric, with OCR text or a verified transcript | Difference in marks estimates the cost of reading errors on text-sufficient items. |
| D   Vision plus transcript | Same vision model as A, same crop, plus OCR | Value of an additional reader, including its inference cost. |
| E   Routed / commercial | Rules, text, vision and teacher review versus one vendor service | Actual workflow cost and post-review quality at the same teacher-minute budget. |

Blindly double-mark the test answers. Report model-only and teacher-corrected results separately.

Record pre-review exact agreement, error in marks, overmarks, undermarks and criterion-level errors. Define material error in advance. Bootstrap paired differences by pupil or worksheet. Stratify by grade, script, photo quality, item type, and incomplete/missing pages. Compare coverage at fixed accepted-item risk.

## A local price reference for buying or building

Illustrative four-page worksheet and 10,000 completed worksheets per month.

| Cost input | Example assumption | Per completed worksheet |
|---|---|---|
| Vendor inference and processing | GradeSense lists ₹2/page in its entry pack and as low as ₹1.20/page at volume. | ₹8.00 at entry pricing or ₹4.80 at the advertised low rate, before review. |
| Review time | Assume ₹360/hour for a teacher and 30 seconds per reviewed answer. | ₹3.00 each. A 10-item sheet with 10% referred adds ₹3.00 on average. |
| Self-hosting threshold | Assume ₹30,000/month extra fixed costs and ₹2.00/sheet variable machine cost. Match review time. | Against ₹4.80/sheet, break-even is about 10,715 completed sheets/month. |
| Effect of extra referrals | Two additional percentage points reviewed across 10 items cost ₹0.60/sheet. | Net savings fall to ₹2.20/sheet. Break-even rises to about 13,637 sheets/month. |

At the illustrative 10,000 sheets/month, the volume-priced vendor is cheaper in both scenarios.

[Vendor rate source](https://gradesense.in/pricing)  
All other numbers are illustrative assumptions, not a quote or measurement. Compare taxes, annual minimums, storage, operator labour, retries, audits and identical scope. Break-even = incremental monthly fixed cost / (vendor variable cost minus build variable cost minus additional review). If the denominator is nonpositive, buying remains cheaper on these assumptions.

## Procurement and pilot scorecard

Run Smart Paper, AssessPrep and GradeSense on the same authorized, de-identified evaluation pack.

| Question | Evidence to request | Decision measure |
|---|---|---|
| Can it score our answers? | Give each vendor identical scans and a teacher-approved rubric. Include negation, diagram labels and valid alternative methods. | Criterion-level marks, missing-item rate, overmarks and undermarks by item type. |
| Can teachers find and fix errors? | Ask reviewers to resolve a blinded mix of correct and incorrect outputs. Include missing continuations. | Seconds to review, error escape rate and complete evidence export. |
| What will we actually pay? | Ask for pricing on the same pages, items, reruns and volume, plus API, storage, support and minimums. | Rupees per completed worksheet including all teacher and centre time. |
| Can the school operate it? | Confirm pupil-data terms, retention and deletion, permitted regions, roles and version history. Test bulk export and regrading. | Reject options that fail a required data or operational condition. |

Buy if a vendor meets the same gates at lower full cost. Build only the routes with a demonstrated advantage.

[Source](https://www.getsmartpaper.com/pricing)  
[Source](https://www.assessprep.com/features/papermode)  
[Source](https://gradesense.in/pricing)

## Eight weeks to a release decision

Assumes one ML engineer, one product engineer, teachers covering the sampled subjects, grades and scripts and an adjudicator.

| When | Deliverable | Decision |
|---|---|---|
| Weeks 1–2 | Sample maths, languages, social studies and science across primary, middle and secondary grades. Freeze supplied keys and baseline teacher time. Target 1,200 items grouped by pupil: 400 development, 300 calibration, 500 locked. | Double-mark and adjudicate the locked set. Collect verified transcripts on at least 200 text items. |
| Weeks 3–4 | Run A–D and vendor trials, then calibrate routing for E. Keep a separate unseen-edition test. | Freeze model versions, review thresholds, full-cost assumptions and scope before opening the lockbox. |
| Weeks 5–6 | Exercise retry, rescan and regrading. Test missing pages, alternate correct answers and mixed scripts. | Proposed gates: ≥50% auto-coverage, upper 95% material-error bound <2% on accepted items, ≥20% full-cost saving over direct vision. |
| Weeks 7–8 | Shadow normal marking at one centre, sample accepted work and record actual review minutes. | Release only qualified combinations of subject, grade band, script and response type. Keep teacher sign-off on underpowered slices. Roll back a failing route. |

Define a material error as ≥1 mark, or a wrong zero/full decision on a fractional item. Check the bound with pupil clustering.

Five hundred locked items may be inadequate for slice-specific release. With zero events in 150 independent accepted items, a one-sided 95% bound is roughly 2%. Student-level correlation lowers the effective sample size. If the budget cannot establish the bound, retain teacher sign-off and expand collection.

## Product directory

A provider page establishes what its publisher advertises. An indexed listing was discoverable, but its page could not be reopened for verification. The scan used English, French, Portuguese, Chinese and Japanese search terms, including handwritten answer checking, paper grading, OCR, rubric scoring and subjective exam evaluation. Variants and mirrors were consolidated. Domain and teacher fit determine shortlist placement. No trial accounts were created and no pupil data was sent to vendors.

### India and board-style papers

- **AssessPrep.** Paper Mode maps scanned answers to questions. Teachers can override suggested marks. [Provider page](https://www.assessprep.com/features/papermode)
- **E-Valuate AI.** Rubric-based grading with marked PDFs and question-level results. Vendor also describes OCR and generative AI. [Provider page](https://evaluate-ai.app/)
- **Kwilo.** Phone photos or scans, item feedback and a rubric audit trail. [Provider page](https://www.kwilo.ai/solutions/handwritten-answer-sheet-grading/)
- **Proctor AI.** Class PDF and teacher instructions produce annotated papers and a class report. [Provider page](https://www.proctorai.io/)
- **Eklavvya.** Offers a handwritten checking workflow. Its separate typed-answer guide documents faculty seed marking. [Provider page](https://www.eklavvya.com/ai-answer-sheet-checking/)
- **EXAMOS.** Advertises stepwise partial credit against a supplied mark scheme. [Provider page](https://examos.theagenticuniverse.com/)
- **Chanakya AI.** Handwritten answers, partial credit and explanations. [Provider page](https://aichanakya.in/)
- **MarkWell.** Offers collection and scanning of paper bundles plus teacher review and release. [Provider page](https://markwell.co.in/)
- **Parakh.** School answer evaluation is advertised. Procurement and feature details need confirmation. [Indexed listing](https://www.parakh-ai.com/schools)
- **EvalAI.** Advertises OCR extraction followed by evaluation. [Provider page](https://home.evalai.dev/)
- **Evalora.** Smart Feedback is a regional lead. Confirm supported submissions and scoring outputs. [Indexed listing](https://www.evalora.tech/)

### Teacher and institution products

- **Gradescope.** Groups eligible responses on fixed templates for instructor approval and grading. [Provider page](https://guides.gradescope.com/hc/en-us/articles/24838908062093-AI-assisted-grading-and-answer-groups)
- **Inspera Graide.** Reuses teachers’ previous marking decisions on recurring answers. [Provider page](https://www.graide.co.uk/how-it-works)
- **GradeLab.** Handwritten grading and human on-screen marking are separate options. Institutional pricing depends on volume. [Provider page](https://gradelab.io/pricing)
- **GradeWithAI.** Class PDF splitting and rubric grading of photographed work, including labeled diagrams. [Provider page](https://www.gradewithai.com/grading/handwritten-assignment-grading)
- **SwiftGrade.** Accepts existing assessments and returns question-level feedback. [Provider page](https://help.goswiftgrade.com/)
- **CoGrader.** Supports splitting or merging scanned pages before rubric grading of writing. [Provider page](https://intercom.help/cograder/en/articles/9879780-how-to-import-and-grade-handwritten-essays-with-cograder)
- **Edexia.** Positions its curriculum-specific essay scorer as an additional marker. [Provider page](https://www.edexia.ai/how-it-works)
- **EssayGrader.** Advertises rubric criteria for handwritten, typed and video work. [Provider page](https://www.essaygrader.ai/tools/ai-grader)
- **SmartGradr.** Accepts class batches, answer keys and question-specific guidance. [Provider page](https://smartgradr.com/)
- **Marking.ai.** UK school marking workflow. Confirm supported boards and paper inputs during procurement. [Provider page](https://marking.ai/faq)
- **MarkMate UK.** Photographs, PDFs and typed work within a teacher marking workflow. [Provider page](https://www.markmate.co.uk/)
- **Turnitin Paper to Digital.** AI-assisted grouping inside Feedback Studio. Count as a product in the Turnitin family. [Provider page](https://www.turnitin.co.uk/products/feedback-studio/paper-to-digital)

### Regional alternatives

- **Gingo.** Compilatio describes OCR on photographed scripts and pre-marking for teacher validation. [Provider page](https://www.compilatio.net/produit/gingo/)
- **Evalcams.** Sorts scanned batches by pupil, applies the teacher’s mark scheme and presents proposed grades. [Provider page](https://www.evalcams.com/fonctionnalites)
- **Clasa AI.** Imports photographs or digital work and supports teacher approval and export. [Provider page](https://clasa.ai/fr/correction-copies-ia)
- **Correxio.** French handwritten-copy correction offer. Verify trial availability. [Indexed listing](https://www.correxio.com/correction-copies-manuscrites)
- **Acadence.** Proposed marks include supporting lines of work. Unclear handwriting can be flagged. [Provider page](https://acadence.net/)
- **Sayo.** Guide advertises rubric marking for PDFs, essays and worksheets. [Provider page](https://sayo.ai/en/guides/ai-marker)
- **iFLYTEK Spark.** Chinese school product combining dedicated marking hardware with an assessment workflow. [Provider page](https://edu.iflytek.com/solution/school/the-spark-ai-grader)
- **MathPub Scorer.** Japanese written-answer scoring with teacher-set criteria, review and correction. [Provider page](https://wp.dynaxt.co.jp/products/dyna-edu/mathpub-scorer/)
- **Teachy.** Brazilian grading product. Verify handwritten input and rubric-level export. [Indexed listing](https://www.teachy.com.br/pt-BR/grading)
- **Corrigiu.** Brazilian exam and essay grading offer. Confirm page matching and handwriting support. [Indexed listing](https://www.corrigiu.com.br/)
- **Veredictum.** Offers correction of essays and open responses. Confirm the supported scan formats. [Indexed listing](https://veredictum.ia.br/)
- **Saiten Navi.** Japanese answer recognition supports characters, words and sentences. Includes an installable option. [Provider page](https://www.kyoikusw.co.jp/campaign-pages/saiten-navi/)

### More worksheet and subject specialists

- **GradeSense.** Indian per-page pricing and teacher score overrides. Use as a buy-side price baseline. [Provider page](https://gradesense.in/pricing)
- **Smart Paper.** Separates multiple-choice grading from paid handwriting processing. [Provider page](https://www.getsmartpaper.com/pricing)
- **MeraTutor.AI.** Creates printable worksheets and evaluates returned handwritten work. [Provider page](https://www.meratutor.ai/generate-ai-worksheet-evaluate/)
- **SmartPrep.** Combines chapter-based worksheet creation and handwritten assessment. [Provider page](https://smartprepcbse.com/)
- **Evalezy.** Publishes examples of annotated school scripts and links to API documentation. [Provider page](https://evalezy.com/)
- **GradeEase.** Advertises OCR extraction and board-oriented rubrics. [Provider page](https://www.gradeease.com/)
- **EvalBee.** Optical mark recognition for constrained responses. Useful objective-item benchmark. [Provider page](https://www.evalbee.com/)
- **Examino.** QR-assisted collection and paper splitting reduce manual identification work. [Provider page](https://examino.ai/en/features/handwritten-grading)
- **AIDE AI.** Handwritten exam-paper grading offer. Compare evidence visibility at review. [Provider page](https://learningaide.ai/handwritten-ai-grading)
- **GradeOptics.** Shows the proposed mark beside the student’s writing for approval. [Provider page](https://gradeoptics.com/guides/ai-grading-handwritten-exams)
- **GradingPal.** Advertises handwritten short answers, long answers and calculations. [Indexed listing](https://www.gradingpal.com/ai-worksheet-grader)
- **Ed.ai.** High-school math specialist offering step-level partial credit. [Provider page](https://ed.ai/en/product/ai-grading)
- **EdLight.** Analyzes photographed mathematics and groups pupils by mastery. Instructional comparator. [Provider page](https://www.edlight.com/product)
- **MathSense AI.** Applies teacher point values to handwritten steps for teacher review. [Provider page](https://mathsense.ai/ai-math-grader)
- **MarkScanner.** Handwritten math test marking oriented around worked steps. [Provider page](https://markscanner.ca/)
