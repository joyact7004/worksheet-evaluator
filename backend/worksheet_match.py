"""Shared worksheet heading to answer-key title matching."""

import re
import unicodedata


def chapter_test_text(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = " ".join(re.findall(r"[a-z0-9]+", value))
    value = re.sub(r"\b(?:maths|mathematics)\b", "math", value)
    return re.sub(r"\bpart ii\b", "part 2", value)


def matching_keys(heading, candidates):
    if not heading["worksheet_number"].strip():
        if chapter_test_text(heading["worksheet_title"]) != "chapter end test":
            return []
        grade = re.search(r"\b(?:class|grade)\s*(\d+)\b", heading["class_label"], re.I)
        subject = chapter_test_text(heading["subject"])
        chapter = chapter_test_text(heading["chapter"])
        if not grade or not subject or not re.fullmatch(r"chapter\s*\d+(?: .+)?", chapter):
            return []
        # Match the whole subject between class and chapter: Science and Social Science
        # can share a grade and chapter number. Include the chapter name when supplied.
        chapter = re.sub(r"^chapter\s*", "chapter ", chapter)
        expected = re.compile(r"\b(?:class|grade)\s*" + grade[1] + " " + re.escape(subject)
                              + " " + re.escape(chapter) + r"\b")
        matches = []
        for wid, key_title in candidates.items():
            key = chapter_test_text(key_title)
            if (re.search(r"\bchapter end test\b", key) and expected.search(key)
                    and not re.search(r"\bworksheet\s*\d+\b", key)):
                matches.append(wid)
        return matches

    normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
    title = normalize(heading["worksheet_title"])
    subject = normalize(heading["subject"])
    number = normalize(heading["worksheet_number"])
    heading_class = re.search(r"\b(?:class|grade)\s*(\d+)\b", heading["class_label"], re.IGNORECASE)
    chapter = re.search(r"\bchapter\s*(\d+)\b", heading["chapter"], re.IGNORECASE)
    return [wid for wid, key_title in candidates.items()
            if title and subject and number and title in normalize(key_title)
            and subject in normalize(key_title)
            and re.search(r"\bworksheet\s+" + re.escape(number) + r"\b", normalize(key_title))
            and (not heading_class or not re.search(r"\bclass\s*(\d+)\b", key_title, re.IGNORECASE)
                 or heading_class.group(1) == re.search(r"\bclass\s*(\d+)\b", key_title, re.IGNORECASE).group(1))
            and (not chapter or not re.search(r"\bchapter\s*(\d+)\b", key_title, re.IGNORECASE)
                 or chapter.group(1) == re.search(r"\bchapter\s*(\d+)\b", key_title, re.IGNORECASE).group(1))]
