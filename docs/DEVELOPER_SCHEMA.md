# GitaLingo Data Schema for Application Developers

This document describes the data model and the supported ways to load it into a client application. `database/gita_duolingo.db` is the source corpus and generation database. The Prisma seed transforms that content into the app hierarchy described below; the active MongoDB database is `gita_duolingo_prisma`.

## Corpus at a glance

- Course: `bhagavad-gita-foundations`
- Chapters: 18
- Verse records: 701 (the source numbering includes BG 13.1; editions that omit this verse commonly report 700)
- Active questions: 774 across 129 lesson quizzes, each with six four-choice questions.
- Vocabulary records: 12,637 (44 empty/numeric fragments removed)
- Per-verse lesson paths: 2,804
- Thematic curriculum: 10 ordered sections select questions from the active bank by passage.
- All verse records have `meaning_en`; meanings are generated learning explanations of 50–60 words. `translation_en` is the underlying English translation and must not be confused with this contextual meaning.

## Files to consume

| File | Use |
|---|---|
| `exports/curriculum.json` | Themed sections, objectives, passages, and their current questions. |
| `exports/situation_question_bank_review.csv` | Review all scenarios, primary sources, passages, answers, explanations and individual option feedback. |
| `exports/verses.json` | Verse records with identifiers, Sanskrit, transliteration, translation, meaning, speaker, and attribution. |
| `exports/questions.json` | Flat verse-linked question bank. |
| `exports/gita_duolingo_bundle.json` | Offline-friendly object keyed by `verse_key`, each with a verse and its questions. |
| `exports/chapters.json` | Chapter metadata. |
| `exports/gita_duolingo.sql` | SQL import/export representation. |
| `database/gita_duolingo.db` | SQLite database. |
| `exports/structure_metadata.json` | Counts and per-chapter structural summary for analysis. |

Use the curriculum export for thematic sections and the verse bundle for passage lookup. Deduplicate by `question_key` when combining passages. A question can teach several verses within one lesson.

## Active situation course

The default SQLite table is `situation_questions`. Its columns match the legacy question tables. Join `situation_question_verses` on `question_id` for every referenced verse. The primary `verse_key` is an anchor. Join `situation_question_details` for the lesson ID and JSON metadata including the case, original English paraphrase, source and per-choice feedback. Difficulty is provisional.

In Atlas, load `quiz_questions` by `quiz_id` ordered by `order`, then `quiz_options` by `question_id`. Show the complete question text (case, passage and prompt). Use the question explanation for the overall reasoning and the selected option's explanation for targeted feedback. The optional `verse_keys` array contains all supporting verse keys. The optional `source` object names the public reference and records its URL, date when known, and supported facts. Hypotheticals built around real events are introduced in the question.

To rebuild from `data/situation_lessons/` and the approved pilot, run `python scripts/situation_bank.py` followed by `python scripts/export_db.py`. To publish just the quizzes, supply `MONGODB_URI` privately and run `python scripts/publish_situation_mongo.py`. The publisher checks lesson and verse ownership, verifies staging, preserves both previous collections under versioned archive names and verifies the live questions and options. The standard full-seed uploader rebuilds other collections too.

## Source SQLite relational model

The local generation database preserves each verse's source chapter association. The application seed is transformed to the requested lesson-owned verse hierarchy in the Prisma model section below.

### `chapters`

One record per chapter; primary key `id`, unique natural key `chapter_number` (1–18).

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | Source/database identifier. |
| `chapter_number` | integer | Chapter number; stable join key. |
| `name_sanskrit` | string | Sanskrit chapter name. |
| `name_transliterated` | string | Romanized chapter name. |
| `name_meaning` | string | English chapter title/meaning. |
| `summary_en`, `summary_hi` | string/null | Chapter summaries. |
| `verses_count` | integer | Source-reported verse count. |
| `slug` | string/null | Source slug. |

### `verses`

One record per shloka. Join to chapters by `chapter_number`; use `verse_key` as the portable identifier (for example, `BG2.47`).

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | Database identifier. |
| `chapter_number`, `verse_number` | integer | Numeric location. |
| `verse_key` | string | Stable application key, e.g. `BG2.47`; unique. |
| `text_devanagari` | string | Sanskrit verse in Devanagari. |
| `transliteration` | string | Roman transliteration. |
| `word_meanings_raw` | string/null | Source word-by-word gloss, if available. |
| `translation_en` | string | English translation of the verse. |
| `translation_hi` | string/null | Hindi translation, when available. |
| `translation_source` | string/null | Translation attribution/source. Preserve when displaying or redistributing. |
| `meaning_en` | string | 50–60 word learner-oriented contextual explanation. |
| `speaker` | string | Speaker label inferred from the verse. |
| `commentary_summary` | string/null | Reserved optional commentary field. |

The SQLite-backed API also returns `meaning` as an alias of `meaning_en`. In the Prisma/MongoDB content model, translations and contextual meanings are stored as embedded items in `verses.translations[]`, distinguished by `language` and `type`.

### `vocabulary`

One row per Sanskrit term/gloss attached to a verse.

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | Row identifier. |
| `verse_id` | integer | Foreign key to `verses.id`. |
| `verse_key` | string | Portable verse identifier. |
| `word_sanskrit` | string | Sanskrit token in Devanagari script. |
| `word_transliteration` | string/null | Roman transliteration of the Sanskrit token (source IAST-style convention); this is pronunciation support, not an English translation. |
| `meaning_en` | string | English gloss/translation of the Sanskrit token. |
| `grammatical_info` | string | Broad part-of-speech tag (for example, noun, pronoun, verb, adjective, or indeclinable), stored on the word row itself. No additional grammar reference record is used. These tags are inferred from the available gloss and lexical cues, not a full inflectional parse; a Sanskrit form can admit multiple analyses depending on context. For detailed review, use the [Sanskrit Heritage Reader](https://sanskrit.uohyd.ac.in/SKT/index.en.html). |

### `questions`

Verse-linked quiz items. `lesson_level` gives the learning stage; `question_order` sorts questions within a verse.

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | Question identifier. |
| `verse_id`, `verse_key` | integer/string | Verse reference. |
| `chapter_number`, `verse_number` | integer | Numeric location. |
| `lesson_level` | integer | 1 vocabulary, 2 verse structure, 3 meaning/context, 4 philosophical application. |
| `question_order` | integer | Display order for this verse. |
| `question_type` | string | Interaction/answer shape; see below. |
| `difficulty` | enum | `beginner`, `intermediate`, or `advanced`. |
| `instruction` | string | Short UI instruction. |
| `prompt` | string | Question text. |
| `prompt_sanskrit` | string/null | Optional Sanskrit text shown with the prompt. |
| `options` | JSON value | Choices, matching pairs, or other type-specific option data. SQLite stores this as `options_json`; JSON exports/API decode it. |
| `correct_answer` | JSON value | Correct response, with type-dependent shape. SQLite stores `correct_answer_json`; JSON exports/API decode it. |
| `explanation` | string | Feedback/explanation after answering. |
| `hint` | string/null | Optional hint. |
| `xp_points` | integer | XP reward for a correct answer. |

### Interchangeable legacy and current banks

`questions` is the legacy bank. `curated_questions_v2` is the earlier curated
bank. Both tables use the same ordered columns and SQLite types, including the
original app fields above; the v2 metadata columns are additive. Legacy records
receive `legacy` review-state defaults and can leave editorial fields null. The
builder verifies the full column definitions match before committing the new bank.

| Added field | Type | Meaning |
|---|---|---|
| `question_key` | string/null | Stable string key. Legacy rows use `legacy:<id>`; curated rows use keys such as `BG2.47.meaning.01`. |
| `skill`, `concept` | string/null | Learning skill and curriculum concept. |
| `prerequisite_concept`, `prerequisite_verse` | string/null | Concept-based learning dependency and its milestone verse. |
| `source`, `source_question` | string/null | Data provenance and source/candidate stem. |
| `correct_position` | string/null | Correct option position A–D when options are a four-choice list. |
| `sanskrit`, `transliteration`, `base_translation` | string/null | Normalized verse display, Roman transliteration, and attributed reference translation. |
| `status`, `editor_notes` | string/null | Review state and editorial guidance. Current authored rows are `editorial-review-required`; carried-over rows are `legacy-fallback`. |
| `difficulty_status` | string/null | `provisional` for curated estimates; `legacy` for the original bank. |

`python scripts/build_question_bank_v2.py` adds these columns to an existing
legacy table without removing or renaming its original columns, then rebuilds
`curated_questions_v2` with the same schema. It puts the five curated question
types on each of the 122 selected core verses and carries the legacy questions
for other verses into the current table with `status='legacy-fallback'`. That
keeps questions available for every source verse, including each verse in a
six-verse lesson, while making the content's review state explicit. The
review CSV and JSON contain the 610 curated records; the SQLite current table
also contains fallback rows for full-corpus coverage.

Both tables use integer row IDs for app compatibility. Use `question_key` for
stable interchange and joins; do not assume integer IDs are shared between
the two tables. To switch banks in a query, select `questions` or
`curated_questions_v2` as the source table; their columns and decoded answer
shape are the same. Legacy renderers should retain their fallback handling for
the newer types `meaning`, `context`, `inference`, `application`, and
`vocabulary`.

The API and both export scripts use `situation_questions` by default. To switch the
application or export process to the earlier curated bank, set the allowlisted
environment variable before starting it:

```powershell
$env:GITALINGO_QUESTION_TABLE = "curated_questions_v2"
python -m app.api
```

Set it to `questions` to return to the legacy bank. The same setting is read by
`scripts/export_db.py` and `scripts/export_prisma_seed.py`, so a bank switch does
not require changing field mappings or the database structure.

Known verse-level `question_type` values include `match_pairs`, `mcq_vocab`, `mcq_reverse_vocab`, `transliteration_match`, `fill_blank`, `word_order`, `speaker_context`, `translation_mcq`, `true_false`, `philosophical_insight`, `life_scenario`, `metaphor`, `takeaway`, `meaning`, `context`, `inference`, `application`, and `vocabulary`. Build renderers with a fallback because new types may be added.

For ordinary choice questions, `options` is an array of strings and `correct_answer` is a string. For `word_order`, the answer is an ordered value; for `match_pairs`, it is a mapping/object. Do not assume every answer is a string.

**Answer privacy:** exported question records include `correct_answer` for trusted/offline use. Do not send this property to an untrusted client before the learner submits an answer. In a client/server app, serve a safe question DTO without the answer and validate submissions server-side.

### `lessons`

Four learning paths per verse, ordered by `lesson_number` (1–4). Fields: `id`, `verse_key`, `lesson_number`, `title`, `description`, and `total_xp`.

## Thematic curriculum JSON shape

`data/curriculum.json` has `schema_version`, `course_id`, `title`, `language`, `description`, and an ordered `sections` array. Each section contains:

- `id` (stable string), `order`, `title`, `subtitle`, `description`
- `chapter_numbers`: chapters relevant to the section
- `verse_ranges`: one or more `{ "start": "BG2.11", "end": "BG2.30" }` references
- `learning_objectives`: strings
- `questions`: section-specific learning questions

Each thematic question has `id`, `type`, `prompt`, `options`, `correct_answer`, `explanation`, `verse_reference`, and `difficulty`. Thematic question types currently include `multiple_choice`, `true_false`, and `scenario`. IDs are strings and stable; do not parse them as integers. `verse_reference` can identify a single verse or a range.

## MongoDB layout

The active app database is `gita_duolingo_prisma`. Its collections follow the `@@map` names from the app model:

| Collection | `_id` | Relationship |
|---|---|---|
| `scriptures` | BSON ObjectId | Root scripture. |
| `scripture_translations` | BSON ObjectId | Belongs to one scripture. |
| `chapters` | BSON ObjectId | Belongs to scripture; parent of modules. |
| `chapter_translations` | BSON ObjectId | Belongs to one chapter. |
| `modules` | BSON ObjectId | Belongs to one chapter; parent of lessons. |
| `module_translations` | BSON ObjectId | Belongs to one module. |
| `lessons` | BSON ObjectId | Belongs to one module; parent of verses and quiz. |
| `lesson_translations`, `lesson_content_blocks` | BSON ObjectId | Belong to one lesson. |
| `verses` | BSON ObjectId | Belongs to exactly one lesson through `lesson_id`; no chapter foreign key. `verse_key` retains the source location. Its `translations` array embeds `VerseTranslation` values. |
| `verse_words` | BSON ObjectId | Belongs to one verse; `sanskrit` is Devanagari, `transliteration` is Roman Sanskrit, and `meaning` is the English gloss. `grammatical_info` stores the broad part of speech directly on the word record. |
| `quizzes` | BSON ObjectId | One quiz per lesson. |
| `quiz_questions` | BSON ObjectId | Belongs to one quiz. |
| `quiz_options` | BSON ObjectId | Belongs to one quiz question. |

`VerseTranslation` is an embedded Prisma type, so there is no `verse_translations` collection. There is no `lesson_verses` collection either. The earlier `gita_duolingo` database used a different content shape and was removed after migration.

## App Prisma model seed

The supplied application requirement uses the hierarchy `Scripture → Chapter → Module → Lesson → Quiz → QuizQuestion/QuizOption`, with verse and translation tables attached alongside it. Run:

```bash
python scripts/export_prisma_seed.py
```

This creates `exports/prisma_seed_content.json`, with an array for each Prisma content model, deterministic 24-character IDs, relation IDs, and aggregate counts. Its hierarchy is `Scripture → Chapter → Module → Lesson → Verse`. Every verse has exactly one `lessonId`; it has no `chapterId`, and the seed does not create a `LessonVerse` join record. Each module contains at most eight lessons, each lesson has one to six verses, and each verse belongs to one lesson. Verse translations are nested in each Verse record, matching the requirement's embedded `VerseTranslation` type.

Run `python scripts/refine_learning_content.py` to backfill the source vocabulary tags and refresh existing quiz distractors before exporting. The script stores part of speech directly on each existing vocabulary row and does not create a grammar-reference collection or ID.

```text
Scripture 1 ── * Chapter 1 ── * Module 1 ── * Lesson 1 ── * Verse
                                                           ├── * VerseTranslation
                                                           └── * VerseWord
Lesson 1 ── 0..1 Quiz 1 ── * QuizQuestion 1 ── * QuizOption
```

The 10 thematic sections inform the module structure. Verses in overlapping ranges are assigned to the first section, and other verses go into chapter lessons. Each lesson owns at most six verses within one chapter. Every active quiz has six situation questions and every question has four English choices. The 701 verses and 12,637 vocabulary rows remain available alongside the quiz bank.

Translations are embedded in the Verse `translations` array: English `translation_en` is `CONTEMPORARY`; `meaning_en` is `PRACTICAL`; Hindi verse translations are `CONTEMPORARY`. These items have no IDs or verse foreign keys because they are embedded values. Word glosses map to `VerseWord`; the `sanskrit` field is Devanagari, `transliteration` is Roman Sanskrit, and `meaning` is the English gloss. `grammaticalInfo` is populated with a broad part-of-speech label on the existing word record, with no additional grammar reference ID. Quiz source details map to the dedicated `QuizQuestion` fields (`sourceQuestionId`, `verseKey`, `questionType`, `lessonLevel`, `instruction`, `sourceQuestionOrder`, `difficulty`, `promptSanskrit`, `hint`, `answerOptions`, `matchingLeft`, `matchingRight`, and `correctAnswer`); `QuizOption` records hold display options and correctness flags. Fill-in questions have four distinct Sanskrit choices; distractors are selected to resemble the target's form. Other multiple-choice distractors use similar word classes or nearby verse translations and options are shuffled. The seed does not add an undeclared `metadata` field to quiz-question documents. Original thematic question references and full section payload remain available in the `thematic_curriculum` sidecar. Chapter names/summaries are preserved through English, Hindi, and Sanskrit `ChapterTranslation` rows where present.

The content seed follows the fields declared in the supplied models. Source-only `speaker`, `commentary_summary`, and chapter verse-count metadata remain in the SQLite corpus and its exports; they are not added to Prisma Verse or Chapter documents. The full `thematic_curriculum` JSON is retained alongside the model arrays for clients needing the original section payload.

Do not seed `User`, `UserPreferences`, `LessonProgress`, `QuizAttempt`, `QuizAnswer`, `XPTransaction`, `UserStreak`, or `UserAchievement` from this corpus. Those records belong to Firebase-authenticated users and must be created at runtime. `Achievement` definitions are app policy and are likewise not scripture content.

The requirement attachment is a model specification, not a complete Prisma schema file: it does not define `generator`/`datasource`, and its `ObjectId` scalar needs to match the app's selected Prisma provider. Configure that in the application repository before running Prisma generate/migrate/seed. The JSON seed uses string IDs compatible with the specified ObjectId-shaped IDs and carries the relation fields expected by the models.

## HTTP API

The FastAPI service (`app/api.py`) exposes:

| Method / path | Response |
|---|---|
| `GET /api/stats` | Counts for chapters, verses, questions, vocabulary. |
| `GET /api/chapters` | Ordered chapter records. |
| `GET /api/curriculum` | Full thematic curriculum including questions. |
| `GET /api/sections` | Ordered section metadata. |
| `GET /api/sections/{section_id}` | One section with its questions; 404 for an unknown ID. |
| `GET /api/chapters/{chapter_number}/verses` | Verse summaries for a chapter, including `meaning_en` and `meaning`. |
| `GET /api/verses/{verse_key}` | Verse record plus `meaning` alias and `vocabulary`. |
| `GET /api/verses/{verse_key}/quiz?level=1` | Verse-level questions; optional `level` filters 1–4. |
| `POST /api/quiz/validate` | Checks `{ "question_id": 123, "user_answer": ... }`, returns correctness, correct answer, explanation, and XP. |

Interactive API docs are at `/docs` when the local FastAPI server is running.

## Integration notes

1. Treat IDs and `verse_key` as opaque identifiers. Sort chapters/verses/questions by their explicit numeric order fields.
2. Render `meaning_en` as the short learning explanation and `translation_en` as the verse translation; expose attribution from `translation_source`.
3. Support Unicode Sanskrit (UTF-8) end-to-end and a sensible font fallback.
4. Decode JSON fields only when loading SQLite directly. In JSON exports, API responses, and MongoDB documents, `options` and `correct_answer` are already decoded.
5. Keep curriculum section questions separate from verse-level questions; they have distinct IDs and schemas.
6. Read `src/gitalingo/schema.py` for the exact SQLite DDL and `scripts/upload_to_mongodb.py` for the legacy MongoDB mapping. `scripts/upload_prisma_seed_to_mongodb.py` loads the current Prisma-shaped content database.
