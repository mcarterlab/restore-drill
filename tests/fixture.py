"""A throwaway database and file tree that every test and the demo build from."""
import os
import sqlite3


def make_db(path, users=4, notes=9):
    conn = sqlite3.connect(path)
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT);
            CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT, owner_id INTEGER);
            """
        )
        for i in range(1, users + 1):
            conn.execute("INSERT INTO users (email, name) VALUES (?, ?)",
                         ("user%d@example.test" % i, "User %d" % i))
        for i in range(1, notes + 1):
            conn.execute("INSERT INTO notes (body, owner_id) VALUES (?, ?)",
                         ("note body %d" % i, (i % users) + 1))
        conn.commit()
    finally:
        conn.close()
    return path


def add_row(db, table="notes", **cols):
    conn = sqlite3.connect(db)
    try:
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        conn.execute("INSERT INTO %s (%s) VALUES (%s)" % (table, names, marks),
                     tuple(cols.values()))
        conn.commit()
    finally:
        conn.close()


def make_files(path, count=3):
    os.makedirs(path, exist_ok=True)
    for i in range(1, count + 1):
        with open(os.path.join(path, "attachment-%d.txt" % i), "w", encoding="utf-8") as f:
            f.write("attachment %d\n" % i)
    return path
