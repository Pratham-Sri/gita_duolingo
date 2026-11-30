"""Export source data using the app's Chapter -> Module -> Lesson -> Verse model."""

import hashlib
import csv
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from gitalingo.learning_content import grammatical_info
from gitalingo.transliteration import normalize_sanskrit_word

DB_PATH = ROOT / "database" / "gita_duolingo.db"
OUT_PATH = ROOT / "exports" / "prisma_seed_content.json"
PRACTICAL_PATH = ROOT / "data" / "practical_meanings.json"
QUESTION_TABLE = os.environ.get("GITALINGO_QUESTION_TABLE", "situation_questions")
if QUESTION_TABLE not in {"questions", "curated_questions_v2", "situation_questions"}:
    raise ValueError("Unknown GITALINGO_QUESTION_TABLE")
NOW = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def oid(kind: str, key: str) -> str:
    """Return a stable 24-character value suitable for BSON ObjectId conversion."""
    return hashlib.sha256(f"gitalingo:{kind}:{key}".encode("utf-8")).hexdigest()[:24]


def read_rows(conn, sql):
    return [dict(row) for row in conn.execute(sql).fetchall()]


def range_keys(section, verse_by_number):
    keys = set()
    for ref in section.get("verse_ranges", []):
        start = re.fullmatch(r"BG(\d+)\.(\d+)", ref.get("start", ""))
        end = re.fullmatch(r"BG(\d+)\.(\d+)", ref.get("end", ref.get("start", "")))
        if not start or not end:
            continue
        start_ch, start_v = map(int, start.groups())
        end_ch, end_v = map(int, end.groups())
        for chapter in range(start_ch, end_ch + 1):
            lo = start_v if chapter == start_ch else 1
            hi = end_v if chapter == end_ch else max(
                (v for ch, v in verse_by_number if ch == chapter), default=0
            )
            keys.update(
                verse_by_number[(chapter, verse)]["verse_key"]
                for verse in range(lo, hi + 1)
                if (chapter, verse) in verse_by_number
            )
    return keys


def partition_module_verses(keys, verse_by_key, max_verses=6):
    """Split verse keys into nonempty, chapter-homogeneous groups of at most six."""
    by_chapter = defaultdict(list)
    for key in sorted(keys, key=lambda item: (
        verse_by_key[item]["chapter_number"], verse_by_key[item]["verse_number"]
    )):
        by_chapter[verse_by_key[key]["chapter_number"]].append(key)
    chunks = []
    for chapter in sorted(by_chapter):
        chapter_keys = by_chapter[chapter]
        chunks.extend(
            chapter_keys[start:start + max_verses]
            for start in range(0, len(chapter_keys), max_verses)
        )
    if not chunks or any(not chunk or len(chunk) > max_verses for chunk in chunks):
        raise ValueError("Every lesson must contain between one and six verses")
    return chunks


def group_lesson_chunks(chunks, max_lessons=8):
    """Create additional modules when needed, keeping at most eight lessons each."""
    return [chunks[start:start + max_lessons] for start in range(0, len(chunks), max_lessons)]


def practical_meanings():
    """Build application-first copy from verse-aligned everyday-life Q&A candidates."""
    data = json.loads(PRACTICAL_PATH.read_text(encoding="utf-8")) if PRACTICAL_PATH.exists() else {}
    return data


def main():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    chapters = read_rows(conn, "SELECT * FROM chapters ORDER BY chapter_number")
    chapter_by_num = {chapter["chapter_number"]: chapter for chapter in chapters}
    verses = read_rows(conn, "SELECT * FROM verses ORDER BY chapter_number, verse_number")
    words = read_rows(conn, "SELECT * FROM vocabulary ORDER BY verse_key, id")
    questions = read_rows(
        conn,
        f"SELECT * FROM {QUESTION_TABLE} ORDER BY chapter_number, verse_number, lesson_level, question_order",
    )
    curriculum = json.loads((ROOT / "data" / "curriculum.json").read_text(encoding="utf-8"))
    practical_by_key = practical_meanings()
    conn.close()

    scripture_id = oid("scripture", "bhagavad-gita")
    records = defaultdict(list)
    records["scriptures"].append({
        "id": scripture_id, "slug": "bhagavad-gita", "title": "Bhagavad Gita",
        "description": "The Bhagavad Gita, organized as a structured Sanskrit learning course.",
        "author": None, "tradition": "Hindu", "coverImage": None,
        "status": "PUBLISHED", "totalChapters": len(chapters),
        "createdAt": NOW, "updatedAt": NOW,
    })
    records["scriptureTranslations"].append({
        "id": oid("scripture_translation", "bhagavad-gita:en"), "scriptureId": scripture_id,
        "language": "en", "title": "Bhagavad Gita",
        "description": "A thematic and verse-by-verse learning course.",
    })

    chapter_id_by_num = {}
    chapter_module_orders = defaultdict(lambda: 1)
    for chapter in chapters:
        number = chapter["chapter_number"]
        chapter_id = oid("chapter", str(number))
        chapter_id_by_num[number] = chapter_id
        records["chapters"].append({
            "id": chapter_id, "scriptureId": scripture_id, "number": number,
            "slug": f"chapter-{number}", "title": chapter["name_transliterated"] or f"Chapter {number}",
            "description": chapter.get("summary_en"), "difficulty": "BEGINNER",
            "status": "PUBLISHED", "order": number,
            "createdAt": NOW, "updatedAt": NOW,
        })
        for language, title, description in (
            ("en", chapter.get("name_meaning") or f"Chapter {number}", chapter.get("summary_en")),
            ("hi", chapter.get("name_meaning") or f"अध्याय {number}", chapter.get("summary_hi")),
            ("sa", chapter.get("name_sanskrit"), None),
        ):
            if title:
                records["chapterTranslations"].append({
                    "id": oid("chapter_translation", f"{number}:{language}"),
                    "chapterId": chapter_id, "language": language,
                    "title": title, "description": description,
                })

    verse_by_number = {(v["chapter_number"], v["verse_number"]): v for v in verses}
    verse_by_key = {v["verse_key"]: v for v in verses}

    # A Verse belongs to exactly one Lesson. Thematic sections get first claim
    # on their referenced verses; overlapping ranges use the earliest section.
    # Verses not claimed by a theme go in that chapter's core lesson. If a
    # chapter is fully theme-covered but has no theme module anchored to it,
    # keep its verses in a chapter-owned core lesson instead.
    lesson_owner = {}
    section_verse_keys = {}
    for section in curriculum["sections"]:
        keys = range_keys(section, verse_by_number)
        section_verse_keys[section["id"]] = keys
        for key in sorted(keys):
            lesson_owner.setdefault(key, f"theme:{section['id']}:{verse_by_key[key]['chapter_number']}")
    theme_anchor_chapters = {
        section["chapter_numbers"][0]
        for section in curriculum["sections"] if section.get("chapter_numbers")
    }
    for chapter in chapters:
        number = chapter["chapter_number"]
        chapter_keys = [v["verse_key"] for v in verses if v["chapter_number"] == number]
        if all(key in lesson_owner for key in chapter_keys) and number not in theme_anchor_chapters:
            for key in chapter_keys:
                lesson_owner[key] = f"chapter:{number}"
        for key in chapter_keys:
            lesson_owner.setdefault(key, f"chapter:{number}")

    lesson_id_by_verse = {}
    lesson_order_by_module = defaultdict(int)
    module_order_by_chapter = defaultdict(lambda: 1)

    def add_module(chapter_number, slug, title, description, kind):
        module_id = oid("module", slug)
        module_order_by_chapter[chapter_number] += 1
        order = module_order_by_chapter[chapter_number] - 1
        chapter_id = chapter_id_by_num[chapter_number]
        records["modules"].append({
            "id": module_id, "chapterId": chapter_id, "slug": slug,
            "title": title, "description": description, "order": order,
            "status": "PUBLISHED", "createdAt": NOW, "updatedAt": NOW,
        })
        records["moduleTranslations"].append({
            "id": oid("module_translation", f"{slug}:en"), "moduleId": module_id,
            "language": "en", "title": title, "description": description,
        })
        return module_id

    def add_lesson(module_id, slug, title, description, order, objectives=None):
        lesson_id = oid("lesson", slug)
        records["lessons"].append({
            "id": lesson_id, "moduleId": module_id, "slug": slug,
            "title": title, "description": description, "order": order,
            "estimatedMinutes": None, "difficulty": "BEGINNER", "xpReward": 50,
            "status": "PUBLISHED", "createdAt": NOW, "updatedAt": NOW,
        })
        records["lessonTranslations"].append({
            "id": oid("lesson_translation", f"{slug}:en"), "lessonId": lesson_id,
            "language": "en", "title": title, "description": description,
        })
        records["lessonContentBlocks"].extend([
            {"id": oid("content_block", f"{slug}:intro"), "lessonId": lesson_id,
             "type": "INTRO", "order": 1, "title": title, "content": description, "metadata": None},
            {"id": oid("content_block", f"{slug}:summary"), "lessonId": lesson_id,
             "type": "KEY_TAKEAWAY", "order": 2, "title": "Learning objectives",
             "content": "\n".join(f"• {item}" for item in (objectives or [])),
             "metadata": None},
        ])
        return lesson_id

    # Chapter modules and lessons own all verses not assigned to thematic lessons.
    for chapter in chapters:
        number = chapter["chapter_number"]
        owner = f"chapter:{number}"
        keys = sorted(k for k, value in lesson_owner.items() if value == owner)
        if not keys:
            continue
        chapter_title = chapter_by_num[number]["name_meaning"]
        desc = f"Study the remaining verses in Chapter {number}: {chapter_title}."
        chunks = partition_module_verses(keys, verse_by_key)
        module_groups = group_lesson_chunks(chunks)
        for module_part, lesson_chunks in enumerate(module_groups, start=1):
            module_slug = f"chapter-{number}-core" if module_part == 1 else f"chapter-{number}-core-part-{module_part}"
            first_verse = lesson_chunks[0][0].split(".")[1]
            last_verse = lesson_chunks[-1][-1].split(".")[1]
            verse_span = first_verse if first_verse == last_verse else f"{first_verse}–{last_verse}"
            module_title = f"Chapter {number}: {chapter_title} — Verses {verse_span}"
            if len(module_groups) > 1:
                module_title += f" (Part {module_part})"
            module_id = add_module(number, module_slug, module_title, desc, "chapter")
            for local_order, chunk in enumerate(lesson_chunks, start=1):
                part_number = (module_part - 1) * 8 + local_order
                lesson_first = chunk[0].split(".")[1]
                lesson_last = chunk[-1].split(".")[1]
                lesson_span = lesson_first if lesson_first == lesson_last else f"{lesson_first}–{lesson_last}"
                part_title = f"Chapter {number}: Verses {lesson_span}"
                lesson_id = add_lesson(
                    module_id, f"chapter-{number}-core-part-{part_number}", part_title,
                    desc, local_order,
                )
                for key in chunk:
                    lesson_id_by_verse[key] = lesson_id

    # Thematic sections become modules. Lessons stay chapter-homogeneous to
    # honor @@unique([lessonId, verseNumber]); larger sections split into modules.
    thematic_first_lesson = {}
    for section in curriculum["sections"]:
        section_id = section["id"]
        anchor = (section.get("chapter_numbers") or [1])[0]
        owned = [key for key in section_verse_keys[section_id]
                 if lesson_owner.get(key, "").startswith(f"theme:{section_id}:")]
        chunks = partition_module_verses(owned, verse_by_key)
        module_groups = group_lesson_chunks(chunks)
        for module_part, lesson_chunks in enumerate(module_groups, start=1):
            module_slug = f"theme-{section_id}" if module_part == 1 else f"theme-{section_id}-part-{module_part}"
            module_title = section["title"] if len(module_groups) == 1 else f"{section['title']} — Module {module_part}"
            module_id = add_module(anchor, module_slug, module_title, section["description"], "theme")
            for local_order, chunk in enumerate(lesson_chunks, start=1):
                lesson_number = (module_part - 1) * 8 + local_order
                suffix = f"-part-{lesson_number}" if len(chunks) > 1 else ""
                lesson_title = section["subtitle"] if not suffix else f"{section['subtitle']} — Lesson {lesson_number}"
                lesson_id = add_lesson(
                    module_id, f"{section_id}{suffix}", lesson_title,
                    section["description"], local_order, section.get("learning_objectives"),
                )
                for key in chunk:
                    lesson_id_by_verse[key] = lesson_id
                thematic_first_lesson.setdefault(section_id, lesson_id)
        theme_lesson_id = thematic_first_lesson.get(section_id)
        if theme_lesson_id:
            records["lessonContentBlocks"].append({
                "id": oid("thematic_content", f"{section_id}:range"),
                "lessonId": theme_lesson_id, "type": "EXPLANATION", "order": 3,
                "title": "Verse references", "content": section["description"],
                "metadata": json.dumps({
                    "sectionId": section_id, "verseRanges": section.get("verse_ranges", []),
                    "chapterNumbers": section.get("chapter_numbers", []),
                }, ensure_ascii=False),
            })

    if set(lesson_id_by_verse) != set(verse_by_key):
        raise ValueError("Every source verse must belong to exactly one lesson")

    verse_id_by_key = {}
    for verse in verses:
        key = verse["verse_key"]
        verse_id = oid("verse", key)
        verse_id_by_key[key] = verse_id
        records["verses"].append({
            "id": verse_id, "lessonId": lesson_id_by_verse[key],
            "verseKey": key, "verseNumber": verse["verse_number"],
            "sanskrit": verse["text_devanagari"], "transliteration": verse["transliteration"],
            "audioUrl": None, "translations": [],
            "createdAt": NOW, "updatedAt": NOW,
        })
        for language, kind, content, source in (
            ("en", "CONTEMPORARY", verse.get("translation_en"), verse.get("translation_source")),
            ("en", "PRACTICAL", practical_by_key.get(key, {}).get("practical_meaning"), "GitaLingo modern-life application; draft for editorial review"),
            ("hi", "CONTEMPORARY", verse.get("translation_hi"), None),
        ):
            if content:
                records["verses"][-1]["translations"].append({
                    "language": language, "type": kind,
                    "content": content, "source": source, "author": None,
                    "createdAt": NOW, "updatedAt": NOW,
                })

    word_positions = defaultdict(int)
    for word in words:
        key = word["verse_key"]
        word_positions[key] += 1
        sanskrit, transliteration = normalize_sanskrit_word(word["word_sanskrit"])
        records["verseWords"].append({
            "id": oid("verse_word", f"{key}:{word['id']}"),
            "verseId": verse_id_by_key[key], "position": word_positions[key],
            "sanskrit": sanskrit,
            "transliteration": word.get("word_transliteration") or transliteration,
            "meaning": word["meaning_en"],
            "grammaticalInfo": word.get("grammatical_info") or grammatical_info(
                word["word_sanskrit"], word["meaning_en"],
            ),
        })

    def add_question(lesson_id, source_id, qtype, prompt, explanation, points, order,
                     source_fields, options, answer):
        question_id = oid("quiz_question", str(source_id))
        records["quizQuestions"].append({
            "id": question_id, "quizId": quiz_id_by_lesson[lesson_id], "type": qtype,
            "question": prompt, "explanation": explanation, "points": points,
            "order": order,
            "sourceQuestionId": source_fields.get("sourceQuestionId"),
            "verseKey": source_fields.get("verseKey"),
            "questionType": source_fields.get("questionType"),
            "lessonLevel": source_fields.get("lessonLevel"),
            "instruction": source_fields.get("instruction"),
            "sourceQuestionOrder": source_fields.get("sourceQuestionOrder"),
            "difficulty": source_fields.get("difficulty"),
            "promptSanskrit": source_fields.get("promptSanskrit"),
            "hint": source_fields.get("hint"),
            "answerOptions": source_fields.get("answerOptions"),
            "matchingLeft": source_fields.get("matchingLeft"),
            "matchingRight": source_fields.get("matchingRight"),
            "correctAnswer": source_fields.get("correctAnswer"),
        })
        for index, option in enumerate(options if isinstance(options, list) else [], start=1):
            value = option if isinstance(option, str) else json.dumps(option, ensure_ascii=False)
            records["quizOptions"].append({
                "id": oid("quiz_option", f"{source_id}:{index}"), "questionId": question_id,
                "value": value, "label": value,
                "isCorrect": isinstance(answer, str) and value.strip().casefold() == answer.strip().casefold(),
                "explanation": None, "order": index,
            })

    quiz_id_by_lesson = {}
    for lesson in records["lessons"]:
        lesson_id = lesson["id"]
        quiz_id = oid("quiz", lesson["slug"])
        quiz_id_by_lesson[lesson_id] = quiz_id
        records["quizzes"].append({
            "id": quiz_id, "lessonId": lesson_id, "title": f"{lesson['title']} Quiz",
            "description": lesson.get("description"), "passingScore": None,
            "maxAttempts": None, "createdAt": NOW, "updatedAt": NOW,
        })

    question_order = defaultdict(int)
    type_map = {
        "match_pairs": "MATCHING", "word_order": "ORDERING",
        "fill_blank": "FILL_BLANK", "true_false": "TRUE_FALSE",
    }
    for question in questions:
        key = question["verse_key"]
        lesson_id = lesson_id_by_verse[key]
        question_order[lesson_id] += 1
        options = json.loads(question["options_json"])
        answer = json.loads(question["correct_answer_json"])
        matching = question["question_type"] == "match_pairs" and isinstance(options, dict)
        source_question_key = question.get("question_key") or f"legacy:{question['id']}"
        answer_options = (
            [item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
             for item in options]
            if isinstance(options, list) else None
        )
        add_question(
            lesson_id, f"verse-question:{source_question_key}",
            type_map.get(question["question_type"], "SINGLE_CHOICE"),
            question["prompt"], question["explanation"], question["xp_points"],
            question_order[lesson_id], {
                "sourceQuestionId": source_question_key, "verseKey": key,
                "questionType": question["question_type"], "lessonLevel": question["lesson_level"],
                "instruction": question["instruction"], "sourceQuestionOrder": question["question_order"],
                "difficulty": question["difficulty"], "promptSanskrit": question["prompt_sanskrit"],
                "hint": question["hint"], "answerOptions": answer_options,
                "matchingLeft": options.get("words") if matching else None,
                "matchingRight": options.get("meanings") if matching else None,
                "correctAnswer": answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False),
            }, options if isinstance(options, list) else [], answer,
        )

    for section in curriculum["sections"]:
        lesson_id = thematic_first_lesson[section["id"]]
        for item in section.get("questions", []):
            question_order[lesson_id] += 1
            options = item.get("options", [])
            answer = item.get("correct_answer")
            add_question(
                lesson_id, f"thematic-question:{item['id']}",
                "TRUE_FALSE" if item.get("type") == "true_false" else "SINGLE_CHOICE",
                item["prompt"], item.get("explanation"), 10, question_order[lesson_id], {
                    "sourceQuestionId": None, "verseKey": None,
                    "questionType": item.get("type"), "lessonLevel": None,
                    "instruction": None, "sourceQuestionOrder": None,
                    "difficulty": item.get("difficulty"), "promptSanskrit": None,
                    "hint": None,
                    "answerOptions": options if all(isinstance(value, str) for value in options) else None,
                    "matchingLeft": None, "matchingRight": None,
                    "correctAnswer": answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False),
                }, options, answer,
            )

    result = {
        "schema_version": "prisma-content-seed-v2",
        "source_course_id": curriculum["course_id"], "generated_at": NOW,
        "notes": [
            "Hierarchy: Scripture -> Chapter -> Module -> Lesson -> Verse.",
            "Every Verse has one lessonId and no chapterId. Theme-owned verses are assigned to the first matching theme; overlapping references remain in question metadata.",
            "Every module contains at most eight lessons, and every lesson has one to six verses.",
            "Lessons are chapter-homogeneous to satisfy unique lessonId/verseNumber constraints; larger sections are split across additional modules.",
            "Chapter numbers and source verse keys are retained as verseKey metadata; verseKey is an additive optional field for the supplied Prisma Verse model.",
            "Question level, original question type, answer, options, hints, and references are preserved in QuizQuestion.metadata and QuizOption rows.",
            "User and progress models are runtime application data and are not included in this content seed.",
        ],
        "records": dict(records), "thematic_curriculum": curriculum,
        "counts": {name: len(rows) for name, rows in records.items()},
        "embedded_counts": {
            "verseTranslations": sum(len(verse["translations"]) for verse in records["verses"]),
        },
    }
    if QUESTION_TABLE == "situation_questions":
        from situation_bank import BANK, apply_seed, compile_bank, thematic_course
        bank = compile_bank(records)
        apply_seed(result["records"], bank)
        result["records"]["scriptures"][0]["description"] = "Study the Bhagavad Gita through everyday situations and public events."
        result["counts"] = {k: len(v) for k, v in result["records"].items()}
        result["active_question_bank"] = BANK
        result["thematic_curriculum"] = thematic_course(bank)
    OUT_PATH.parent.mkdir(exist_ok=True)
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote Prisma content seed: {OUT_PATH}")
    print(json.dumps(result["counts"], indent=2))


if __name__ == "__main__":
    main()
