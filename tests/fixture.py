"""Test-side wrapper over :mod:`restore_drill.synth`.

The synthetic data is shipped inside the package because the demo needs it too;
this module only keeps the tests' spelling (`users=`, `notes=`) convenient.
"""
from restore_drill import synth


def make_db(path, users=6, notes=30):
    return synth.make_db(path, rows=(users, notes))


def add_row(db, table="notes", **cols):
    if table != "notes":
        raise ValueError("only the notes table has a helper")
    return synth.add_row(db, body=cols.get("body", "a row written later"),
                         owner_id=cols.get("owner_id", 1))


def make_files(path, count=3):
    return synth.make_files(path, count=count)
