"""The shared writing standard keeps the owner-picked files line (S10 pick G2 C).

This is its own file because test_feedback_chat.py is at its size baseline and may not grow.
"""

from app.services.feedback_prose import WRITING_STANDARD


def test_the_writing_standard_names_a_file_by_its_label():
    assert (
        "Name a file by these labels in place of its file name or path. Write about the work "
        "itself in place of levels or how the assessment works inside." in WRITING_STANDARD
    )
