"""Resolve photographed class headings against a center's configured classes."""
import hashlib
import re


UNKNOWN_NAME = "Unidentified student"
UNKNOWN_CLASS = "Unassigned class"


def unassigned_class_id(center_id):
    return "unassigned-" + hashlib.sha256(center_id.encode()).hexdigest()[:32]


def class_parts(label):
    text = re.sub(r"[^a-z0-9]+", " ", label.lower()).strip()
    match = re.fullmatch(r"(?:(?:class|grade|standard) )?(\d+)(?: (?:section |sec )?([a-z0-9]+))?", text)
    if match:
        return str(int(match[1])), match[2] or ""
    return "", ""


def match_class(classes, label, section):
    grade, embedded_section = class_parts(label)
    if not grade:
        return None
    section = re.sub(r"[^a-z0-9]+", " ", section.lower()).strip()
    section = re.sub(r"^(?:section|sec) ", "", section)
    if section and embedded_section and section != embedded_section:
        return None
    section = section or embedded_section
    matches = [row["id"] for row in classes if class_parts(row["name"])[0] == grade
               and (not section or class_parts(row["name"])[1] == section)]
    return matches[0] if len(matches) == 1 else None
