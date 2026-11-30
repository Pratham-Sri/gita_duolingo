"""Compile the situation course from its editorial sources and existing lesson assignments."""
import csv
import hashlib
import json
import random
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "situation_lessons"
EXPORT = ROOT / "exports"
BANK = "situations_v1"
LETTERS = "ABCD"


def oid(kind, key):
    return hashlib.sha256(f"gitalingo:{kind}:{key}".encode()).hexdigest()[:24]


def keyed_lines(paths):
    result = {}
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, *fields = line.split("|")
            if key in result:
                raise ValueError(f"Repeated key {key} in {path}")
            result[key] = fields
    return result


def passage_keys(chapter, span):
    ends = list(map(int, span.split("-")))
    return [f"BG{chapter}.{i}" for i in range(ends[0], ends[-1] + 1)]


def make_item(key, lesson, index, refs, title, case, passage, skill, question, choices,
              near, explanation, position, source=None):
    # choices[0] is the authored answer. Feedback remains attached when options move.
    answer = choices[0][0]
    options = list(choices[1:])
    rng = random.Random(f"{key}/{index}")
    rng.shuffle(options)
    options.insert(position, choices[0])
    other = next(feedback for label, feedback in options if label == near)
    return dict(question_key=f"situation:{key}:{index}", lesson_id=lesson, order=index,
                verse_keys=refs, case_title=title, case_summary=case, passage=passage,
                skill=skill, question=question, options=[pair[0] for pair in options],
                feedback=dict(options), correct_answer=answer, closest_alternative=near,
                explanation=f"{explanation}\n\nAnother reading to consider: “{near}” {other}",
                source=source or ["Everyday hypothetical", "Original case", "", "", "", "", ""])


def pilot_items(lesson_for):
    notes = keyed_lines([DATA / "pilot_feedback.txt"])
    counts = Counter()
    with (EXPORT / "situation_pilot_review.csv").open(encoding="utf-8-sig", newline="") as file:
        for r in csv.DictReader(file):
            refs = r["verse_keys"].split("|")
            lesson = lesson_for[refs[0]]
            assert lesson == r["lesson_id"]
            counts[lesson] += 1
            opts = [r[f"option_{letter.lower()}"] for letter in LETTERS]
            key = r["question_id"]
            a, why_a, b, why_b = notes[key]
            fb = {a: why_a, b: why_b, r["correct_position"]: r["explanation"],
                  r["closest_distractor"]: r["closest_distractor_rationale"]}
            assert set(fb) == set(LETTERS)
            answer = r["correct_answer"]
            near = opts[LETTERS.index(r["closest_distractor"])]
            explain = (r["explanation"] + " " + r["closest_distractor_rationale"] +
                       "\n\n" + why_a + " " + why_b)
            yield dict(question_key=f"situation:{key}", lesson_id=lesson, order=counts[lesson],
                       verse_keys=refs, case_title=r["case_title"], case_summary=r["case_summary"],
                       passage=r["passage_plain_english"], skill=r["quiz_type"], question=r["question"],
                       options=opts, feedback={v: fb[k] for k, v in zip(LETTERS, opts)},
                       correct_answer=answer, closest_alternative=near, explanation=explain,
                       source=[r["reference_type"], r["source_title"].split(" | ")[0],
                               r["source_title"], r["source_url"], r["source_publication_date"],
                               r["event_date"], r["case_summary"] if r["source_url"] else ""])


def compile_bank(records):
    lesson_for = {v["verseKey"]: v["lessonId"] for v in records["verses"]}
    bank = list(pilot_items(lesson_for))
    foils = keyed_lines([DATA / "editorial_foils.txt"])
    public = keyed_lines(sorted(DATA.glob("references_*.txt")))
    sources = json.loads((DATA / "sources.json").read_text(encoding="utf-8"))
    used = set()
    # Balance the full release including the pilot's already-approved answer keys.
    counts = Counter(i["options"].index(i["correct_answer"]) for i in bank)
    rng = random.Random(31017)
    for path in sorted(DATA.glob("ch*.txt")):
        chapter = int(path.stem[2:])
        for block in path.read_text(encoding="utf-8").strip().split("@")[1:]:
            header, *lines = block.strip().splitlines()
            first, title = header.split(" ", 1)
            key = f"{chapter}.{first}"
            lesson = lesson_for["BG" + key]
            used.add(key)
            facets = [s.split("|") for s in lines[:4]]
            transfers = [s.split("|") for s in lines[4:]]
            assert len(transfers) == 2 and all(len(f) == 5 for f in facets), key
            source_id, target, public_q, wrong, rebuttal = public[key]
            source = sources[source_id]
            for slot in range(6):
                j = slot if slot < 4 else int(transfers[0][0] if slot == 4 else target) - 1
                span, passage, example, reading, reason = facets[j]
                refs = passage_keys(chapter, span)
                assert all(lesson_for[k] == lesson for k in refs), (key, refs)
                others = [i for i in range(4) if i != j]
                rng.shuffle(others)
                case, skill, public_source = example, "Interpret", None
                prompt = "Which reading best accounts for what happens here?"
                explanation = f"{reason} {passage}"
                near = None
                if slot == 2:
                    # Reverse direction: judge complete cases with competing grounds for interpretation.
                    skill = "Apply the passage"
                    case = "A reading group is collecting everyday examples for this passage."
                    prompt = f"Which example would you use to make this point? {reading}"
                    choices = [(example, f"{reason} {passage}")]
                    for n in others:
                        _, _, scene, idea, why = facets[n]
                        choices.append((scene, f"That situation illustrates a different point: {idea} {why}"))
                    explanation = f"{reason} Read the case alongside Krishna and Arjuna's dialogue: {passage} The case makes the distinction concrete: {example}"
                else:
                    if slot == 1:
                        skill = "Choose a response"
                        prompt = "A classmate asks what this case contributes to the passage. Which response would you give?"
                    elif slot == 3:
                        prompt = "Which conclusion stays closest to what both the situation and the passage support?"
                    elif slot == 4:
                        skill = "Transfer"
                        _, case, detail = transfers[0]
                        prompt = "Which idea from the passage transfers to this situation?"
                        explanation = f"{detail} {passage} Compare the same distinction in a second setting: {example} {reason}"
                    elif slot == 5:
                        skill = "Interpret a public reference"
                        case, prompt, public_source = source[-1], public_q, source
                        explanation = f"{rebuttal} {passage} An everyday comparison brings out the distinction: {example} {reason}"
                    choices = [(reading, explanation)]
                    if slot in (0, 1, 5):
                        near = wrong if slot == 5 else foils[key][slot]
                        feedback = rebuttal if slot == 5 else f"{reason} The detail that decides the case is this: {example}"
                        choices.append((near, feedback))
                    for n in others[:4-len(choices)]:
                        _, _, scene, idea, why = facets[n]
                        choices.append((idea, f"Consider where that reading would fit: {scene} {why}"))
                    # Reinforce a second application where one was specifically authored for this facet.
                    if slot == j and j == int(transfers[1][0]) - 1:
                        explanation += f" Consider another setting. {transfers[1][1]} {transfers[1][2]}"
                position = rng.choice([v for v in range(4) if counts[v] == min(counts.get(i, 0) for i in range(4))])
                counts[position] += 1
                bank.append(make_item(key, lesson, slot + 1, refs, title, case, passage, skill,
                                      prompt, choices, near or choices[1][0], explanation, position, public_source))
    assert used == set(public) == set(foils)
    validate(bank, records)
    return bank


def validate(bank, records):
    lessons = {l["id"] for l in records["lessons"]}
    owners = {v["verseKey"]: v["lessonId"] for v in records["verses"]}
    assert set(Counter(i["lesson_id"] for i in bank)) == lessons
    assert set(Counter(i["lesson_id"] for i in bank).values()) == {6}
    assert len({i["question_key"] for i in bank}) == len(bank)
    assert len({(i["lesson_id"], i["order"]) for i in bank}) == len(bank)
    assert len({(i["case_summary"], i["question"], i["passage"]) for i in bank}) == len(bank)
    assert {k for i in bank for k in i["verse_keys"]} == set(owners)
    for i in bank:
        assert all(owners[k] == i["lesson_id"] for k in i["verse_keys"])
        assert len(set(i["options"])) == 4 and set(i["options"]) == set(i["feedback"])
        assert i["closest_alternative"] in i["options"] and i["correct_answer"] != i["closest_alternative"]
        assert all(i["feedback"].values()) and i["correct_answer"] in i["options"]
    assert {i["lesson_id"] for i in bank if i["source"][3]} == lessons


def prompt_for(i):
    return f"{i['case_summary']}\n\nIn plain English: {i['passage']}\n\n{i['question']}"


def source_metadata(i):
    keys = ["reference_type", "publisher", "title", "url", "published", "event_date", "source_summary"]
    return dict(zip(keys, i["source"]))


def thematic_course(bank):
    course = json.loads((ROOT / "data" / "curriculum.json").read_text(encoding="utf-8"))
    for section in course["sections"]:
        def number(key):
            return tuple(map(int, key[2:].split(".")))
        ranges = [(number(r["start"]), number(r.get("end", r["start"]))) for r in section["verse_ranges"]]
        section["questions"] = [
            dict(id=i["question_key"], type="multiple_choice", prompt=prompt_for(i),
                 options=i["options"], correct_answer=i["correct_answer"], explanation=i["explanation"],
                 verse_reference=i["verse_keys"][0], verse_keys=i["verse_keys"], difficulty="intermediate",
                 option_explanations=i["feedback"], source=source_metadata(i))
            for i in bank if any(lo <= number(key) <= hi for key in i["verse_keys"] for lo,hi in ranges)
        ]
    return course


def apply_seed(records, bank):
    quizzes = {q["lessonId"]: q["id"] for q in records["quizzes"]}
    questions, options = [], []
    for i in bank:
        key = i["question_key"]
        qid = oid("quiz_question", key)
        questions.append(dict(id=qid, quizId=quizzes[i["lesson_id"]], type="SINGLE_CHOICE",
            question=prompt_for(i), explanation=i["explanation"], points=10, order=i["order"],
            sourceQuestionId=key, verseKey=i["verse_keys"][0], questionType="life_scenario",
            lessonLevel=4, instruction=i["skill"], sourceQuestionOrder=i["order"], difficulty="intermediate",
            promptSanskrit=None, hint=None, answerOptions=i["options"], matchingLeft=None, matchingRight=None,
            correctAnswer=i["correct_answer"], bank=BANK, verse_keys=i["verse_keys"], case_title=i["case_title"],
            source=source_metadata(i), passage=i["passage"], skill=i["skill"]))
        for n, label in enumerate(i["options"], 1):
            options.append(dict(id=oid("quiz_option", key + ":" + label), questionId=qid,
                value=label, label=label, isCorrect=label == i["correct_answer"],
                explanation=i["feedback"][label], order=n))
    records["quizQuestions"], records["quizOptions"] = questions, options


def write_sqlite(bank):
    with sqlite3.connect(ROOT / "database" / "gita_duolingo.db") as c:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        schema = c.execute("SELECT sql FROM sqlite_master WHERE name='questions'").fetchone()[0]
        c.execute(schema.replace("CREATE TABLE questions", "CREATE TABLE IF NOT EXISTS situation_questions", 1))
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS situation_keys ON situation_questions(question_key)")
        c.execute("CREATE TABLE IF NOT EXISTS situation_question_verses (question_id INTEGER REFERENCES situation_questions(id), verse_key TEXT REFERENCES verses(verse_key), PRIMARY KEY(question_id, verse_key))")
        c.execute("CREATE INDEX IF NOT EXISTS situation_verse ON situation_question_verses(verse_key)")
        c.execute("CREATE TABLE IF NOT EXISTS situation_question_details (question_id INTEGER PRIMARY KEY REFERENCES situation_questions(id), lesson_id TEXT NOT NULL, metadata_json TEXT NOT NULL)")
        verse_ids = dict(c.execute("SELECT verse_key, id FROM verses"))
        for i in bank:
            key = i["question_key"]
            sql_id = 1000000 + int(oid("sqlite_question", key)[:10], 16)
            anchor = i["verse_keys"][0]
            chapter, verse = map(int, anchor[2:].split("."))
            fields = dict(id=sql_id, verse_id=verse_ids[anchor], verse_key=anchor, chapter_number=chapter,
                verse_number=verse, lesson_level=4, question_order=i["order"], question_type="life_scenario",
                difficulty="intermediate", instruction=i["skill"], prompt=prompt_for(i),
                options_json=json.dumps(i["options"], ensure_ascii=False),
                correct_answer_json=json.dumps(i["correct_answer"], ensure_ascii=False),
                explanation=i["explanation"], xp_points=10, question_key=key, skill=i["skill"],
                concept=i["case_title"], source=i["source"][3] or i["source"][1],
                source_question=i["question"], correct_position=LETTERS[i["options"].index(i["correct_answer"])],
                base_translation=i["passage"], status="published", difficulty_status="provisional")
            columns = list(fields)
            update = ",".join(f"{f}=excluded.{f}" for f in columns if f != "id")
            c.execute(f"INSERT INTO situation_questions ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)}) ON CONFLICT(id) DO UPDATE SET {update}", list(fields.values()))
            c.execute("DELETE FROM situation_question_verses WHERE question_id=?", (sql_id,))
            c.executemany("INSERT INTO situation_question_verses VALUES (?,?)", [(sql_id, v) for v in i["verse_keys"]])
            details = dict(case_title=i["case_title"], case_summary=i["case_summary"], passage=i["passage"], question=i["question"], verse_keys=i["verse_keys"], option_explanations=i["feedback"], case_source=source_metadata(i))
            c.execute("INSERT INTO situation_question_details VALUES (?,?,?) ON CONFLICT(question_id) DO UPDATE SET lesson_id=excluded.lesson_id,metadata_json=excluded.metadata_json", (sql_id,i["lesson_id"],json.dumps(details, ensure_ascii=False)))
        active = {r[0] for r in c.execute("SELECT question_key FROM situation_questions")}
        if active != {i["question_key"] for i in bank}:
            raise ValueError("Existing situation keys differ from release. Review retired questions before rebuilding.")


def write_review(bank):
    rows = []
    for i in sorted(bank, key=lambda v: (*map(int,v["verse_keys"][0][2:].split(".")),v["order"])):
        row = dict(question_id=i["question_key"], lesson_id=i["lesson_id"], order=i["order"],
            verse_keys="|".join(i["verse_keys"]), case_title=i["case_title"], case_summary=i["case_summary"],
            passage_plain_english=i["passage"], question_type=i["skill"], question=i["question"])
        row.update({f"option_{k.lower()}": v for k,v in zip(LETTERS,i["options"])})
        row.update(correct_position=LETTERS[i["options"].index(i["correct_answer"])], correct_answer=i["correct_answer"],
                   explanation=i["explanation"], closest_alternative=i["closest_alternative"])
        row.update({f"feedback_{k.lower()}": i["feedback"][v] for k,v in zip(LETTERS,i["options"])})
        row.update(source_metadata(i))
        rows.append(row)
    with (EXPORT / "situation_question_bank_review.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_structure(seed, bank):
    path = EXPORT / "structure_metadata.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    by_chapter = Counter(int(i["verse_keys"][0][2:].split(".")[0]) for i in bank)
    by_verse = Counter(k for i in bank for k in i["verse_keys"])
    for ch in meta["chapters"]:
        ch["questions"] = by_chapter[ch["chapter_number"]]
        ch["questions_per_verse"] = round(ch["questions"] / ch["actual_verses"], 2)
    meta.update(database="gita_duolingo_prisma", active_question_bank=BANK, question_count=len(bank),
                lesson_count=len(seed["records"]["lessons"]), questions_per_lesson=6,
                question_types=[{"question_type":"life_scenario","count":len(bank)}],
                lesson_levels=[{"lesson_level":4,"count":len(bank)}],
                chapter_question_types=[{"chapter_number":c,"question_type":"life_scenario","count":n}
                                        for c,n in sorted(by_chapter.items())],
                questions_per_verse_distribution=[{"questions_per_verse":n,"verse_count":count}
                    for n,count in sorted(Counter(by_verse.values()).items())],
                question_option_shapes=[{"question_type":"life_scenario","option_count":4,"question_count":len(bank)}],
                structural_notes=["Questions are unique per lesson. A question may reference multiple verses.",
                                  "Per-verse distribution counts every passage link. Chapter averages use unique questions.",
                                  "The legacy SQLite lesson_path_count refers to its four stages per verse."],
                skills=dict(Counter(i["skill"] for i in bank)),
                reference_types=dict(Counter(i["source"][0] for i in bank)),
                correct_positions=dict(Counter(LETTERS[i["options"].index(i["correct_answer"])] for i in bank)))
    import re
    meta["mongo_collections"] = {re.sub(r"(?<!^)(?=[A-Z])", "_", k).lower():v for k,v in seed["counts"].items()}
    section_counts = {s["id"]:len(s["questions"]) for s in seed["thematic_curriculum"]["sections"]}
    for section in meta["thematic_sections"]:
        section["question_count"] = section_counts[section["id"]]
    path.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")


def main():
    path = EXPORT / "prisma_seed_content.json"
    seed = json.loads(path.read_text(encoding="utf-8"))
    bank = compile_bank(seed["records"])
    apply_seed(seed["records"], bank)
    write_sqlite(bank)
    write_review(bank)
    seed["counts"].update({k:len(v) for k,v in seed["records"].items()})
    seed["active_question_bank"] = BANK
    seed["thematic_curriculum"] = thematic_course(bank)
    (EXPORT / "curriculum.json").write_text(json.dumps(seed["thematic_curriculum"], ensure_ascii=False, indent=2), encoding="utf-8")
    seed["records"]["scriptures"][0]["description"] = "Study the Bhagavad Gita through everyday situations and public events."
    write_structure(seed, bank)
    path.write_text(json.dumps(seed,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"{len(bank)} questions; {len(seed['records']['quizOptions'])} choices; {len(seed['records']['lessons'])} lessons")


if __name__ == "__main__":
    main()

