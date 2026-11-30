"""Publish only the two quiz collections, keeping prior collections as reversible archives."""
import argparse
import getpass
import hashlib
import json
import os
import sys
import time
from urllib.parse import quote_plus

from upload_prisma_seed_to_mongodb import ROOT, prepare_document

sys.path.insert(0, str(ROOT / ".mongo_runtime"))
from bson import ObjectId
from pymongo import MongoClient, ReplaceOne
from pymongo.errors import PyMongoError

MODELS = {"quiz_questions": "quizQuestions", "quiz_options": "quizOptions"}
INDEXES = {"quiz_questions": [("quiz_id", 1), ("order", 1)],
           "quiz_options": [("question_id", 1), ("order", 1)]}


def exact(collection, docs):
    found = {d["_id"]: d for d in collection.find({})}
    return len(found) == len(docs) and all(found.get(d["_id"]) == d for d in docs)


def sync_course_description(db, records):
    scripture = records["scriptures"][0]
    key = {"_id": ObjectId(scripture["id"])}
    field = {"description": scripture["description"]}
    db.scriptures.update_one(key, {"$set": field})
    if db.scriptures.count_documents({**key, **field}) != 1:
        raise RuntimeError("Could not verify the live course description")


def publish(db, seed, inspect):
    records = seed["records"]
    docs = {c: [prepare_document(d, ObjectId, model) for d in records[model]] for c, model in MODELS.items()}
    release = hashlib.sha256(json.dumps(docs, default=str, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
    parents = {d["_id"]: d["lesson_id"] for d in db.quizzes.find({}, {"lesson_id": 1})}
    for quiz in records["quizzes"]:
        if parents.get(ObjectId(quiz["id"])) != ObjectId(quiz["lessonId"]):
            raise RuntimeError("Mongo quiz/lesson IDs do not match this seed")
    live_verses = {v["verse_key"]: v["lesson_id"] for v in db.verses.find({}, {"verse_key": 1, "lesson_id": 1})}
    if any(live_verses.get(v["verseKey"]) != ObjectId(v["lessonId"]) for v in records["verses"]):
        raise RuntimeError("Mongo verse ownership differs from this seed")
    names = set(db.list_collection_names())
    print("Verified quiz and verse parents:", len(records["quizzes"]), len(records["verses"]), flush=True)
    print("Current quiz collection counts:", {c:db[c].count_documents({}) for c in MODELS}, flush=True)
    if inspect:
        return
    active = {c: c in names and exact(db[c], d) for c,d in docs.items()}
    if all(active.values()):
        sync_course_description(db, records)
        print("Release already live and byte-for-field verified:", release)
        return
    stage = {c:f"{c}_stage_{release}" for c in MODELS}
    backup = {c:f"{c}_before_{release}" for c in MODELS}
    # Refuse to rotate foreign or manually-added records.
    if "quiz_questions" in names and not active["quiz_questions"]:
        known_quizzes = [ObjectId(q["id"]) for q in records["quizzes"]]
        if db.quiz_questions.count_documents({"quiz_id":{"$nin":known_quizzes}}):
            raise RuntimeError("Unrelated quizzes exist in the active question collection")
    pace = min(80, max(1, int(os.environ.get("MONGODB_MAX_OPERATIONS_PER_SECOND", "80"))))
    batch_size = min(40, pace)
    for c, items in docs.items():
        if active[c]:
            continue
        temp = db[stage[c]]
        temp.create_index(INDEXES[c],unique=True)
        for start in range(0,len(items),batch_size):
            batch = items[start:start+batch_size]
            temp.bulk_write([ReplaceOne({"_id":d["_id"]},d,upsert=True) for d in batch],ordered=True)
            time.sleep(len(batch)/pace)
        if not exact(temp,items):
            raise RuntimeError(f"Staged content mismatch in {stage[c]}")
        print("Staged and verified",c,len(items),flush=True)
    # Each rename refuses to overwrite a target. Readers can briefly see no quiz
    # during cutover. Activating questions last ensures their options are available.
    try:
        for c in MODELS:
            if active[c]:
                continue
            names = set(db.list_collection_names())
            if c in names:
                if backup[c] in names:
                    raise RuntimeError(f"Unexpected live and archived versions of {c}")
                db[c].rename(backup[c],dropTarget=False)
            elif backup[c] not in names:
                raise RuntimeError(f"Missing both live and archived {c}")
        for c in ("quiz_options","quiz_questions"):
            if not active[c]:
                db[stage[c]].rename(c,dropTarget=False)
        if not all(exact(db[c],items) for c,items in docs.items()):
            raise RuntimeError("Live records differ from verified staged content")
    except Exception:
        # Restore the old pair if a rotation was interrupted in this process.
        for c in MODELS:
            names = set(db.list_collection_names())
            if backup[c] in names and c in names and stage[c] not in names and exact(db[c],docs[c]):
                db[c].rename(stage[c],dropTarget=False)
        for c in ("quiz_options","quiz_questions"):
            names = set(db.list_collection_names())
            if backup[c] in names and c not in names:
                db[backup[c]].rename(c,dropTarget=False)
        raise
    sync_course_description(db, records)
    print("Verified live release",release,{c:len(items) for c,items in docs.items()},flush=True)
    print("Previous quiz collections:",backup,flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--host")
    parser.add_argument("--user")
    parser.add_argument("--inspect",action="store_true")
    args=parser.parse_args()
    uri=os.environ.get("MONGODB_URI")
    if not uri:
        if not args.host or not args.user:
            parser.error("Set MONGODB_URI or provide --host and --user for a private password prompt")
        password=getpass.getpass("Atlas password: ")
        uri=f"mongodb+srv://{quote_plus(args.user)}:{quote_plus(password)}@{args.host}/"
    try:
        with MongoClient(uri,serverSelectionTimeoutMS=18000,connectTimeoutMS=12000) as client:
            db=client[os.environ.get("MONGODB_PRISMA_DATABASE","gita_duolingo_prisma")]
            seed=json.loads((ROOT/"exports"/"prisma_seed_content.json").read_text(encoding="utf-8"))
            if seed.get("active_question_bank")!="situations_v1":
                raise ValueError("Build the situation seed before publishing")
            publish(db,seed,args.inspect)
    except PyMongoError as err:
        # Some driver exceptions include connection details. Do not print the URI.
        code=getattr(err,"code",None)
        print(f"Mongo publication failed: {type(err).__name__}, server code {code}.",file=sys.stderr)
        for symptom in ("timed out", "SSL handshake failed", "connection refused", "not authorized", "Authentication failed", "No suitable servers"):
            if symptom.lower() in str(err).lower():
                print(symptom, file=sys.stderr)
        raise SystemExit(1)


if __name__=="__main__":
    main()

