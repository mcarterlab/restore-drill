"""Synthetic data: a small database and a few files, so nothing real is required.

Used by the demo and by the test suite. Not imported by the snapshot or drill code
itself - the engine has no opinion about your schema.
"""
import os
import sqlite3


def make_db(path, rows=(6, 30)):
    """Create a two-table database with `rows` = (users, notes) and return its path."""
    users, notes = rows
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                                              email TEXT);
            CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, body TEXT,
                                              owner_id INTEGER);
            """
        )
        for i in range(1, users + 1):
            cur = conn.execute("INSERT INTO users (name, email) VALUES (?, ?)",
                               ("User %d" % i, "user%d@example.invalid" % i))
            owner = cur.lastrowid
            # deal the notes out so the row counts are not trivially symmetric
            for _ in range(notes // users + (1 if i <= notes % users else 0)):
                conn.execute("INSERT INTO notes (body, owner_id) VALUES (?, ?)",
                             ("note for user %d" % owner, owner))
        conn.commit()
    finally:
        conn.close()
    return path


def add_row(db, body="a row written after the snapshot", owner_id=1):
    """Insert one note, the way a live application would while the job is asleep."""
    conn = sqlite3.connect(db)
    try:
        conn.execute("INSERT INTO notes (body, owner_id) VALUES (?, ?)", (body, owner_id))
        conn.commit()
    finally:
        conn.close()


def make_files(path, count=12):
    """`count` small text files, one of which the demo edits in place."""
    os.makedirs(path, exist_ok=True)
    for i in range(1, count + 1):
        with open(os.path.join(path, "attachment-%d.txt" % i), "w", encoding="utf-8") as f:
            f.write("attachment %d\n" % i)
    return path
