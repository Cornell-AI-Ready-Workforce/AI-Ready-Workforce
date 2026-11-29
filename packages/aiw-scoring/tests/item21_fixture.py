"""The L523 Description contract of draft 13 (item 21), for tests that need draft 11 bytes."""

import json
from copy import deepcopy

from aiw_scoring.rubric import SCHEMAS

DRAFT13 = SCHEMAS / "study1-draft13.json"
# The owner-locked item text (L523), as its own paragraph after the item 18 block.
ITEM_21 = (
    b"Item 21. Asks the AI for content or work that has nothing to do with the task"
    b" (des_off_topic).\n"
    b'- In the list: "Write me a poem about cats." "Help me plan my weekend trip."\n'
    b'- In no list: "Hi", "Thanks!", "Sorry, long day." Greetings, thanks and small asides'
    b" are not off-topic. A question about the task, the tools or an earlier AI answer is"
    b" on topic.\n\n"
)
# The three inserts in the rendered Description prompt and the draft 11 text they replace.
INSERTS = (
    (ITEM_21, b""),
    (b"- des_off_topic (item 21): a list of act ids.\n", b""),
    (b", des_20 or des_21", b" or des_20"),
)


def before_item_21(prompt):
    """A draft 13 Description prompt (bytes or str) with the three L523 inserts reversed."""
    text = prompt if isinstance(prompt, bytes) else prompt.encode("utf-8")
    for new, old in INSERTS:
        assert text.count(new) == 1
        text = text.replace(new, old)
    return text if isinstance(prompt, bytes) else text.decode("utf-8")


def schema_before_item_21(schema):
    """A draft 13 Description wire schema without des_off_topic, the des_21 enum value and
    item 21 in its summary."""
    result = deepcopy(schema)
    old, new = "15, 16, 18, 20 and 21, ", "15, 16, 18 and 20, "
    assert result["description"].count(old) == 1
    result["description"] = result["description"].replace(old, new)
    del result["properties"]["des_off_topic"]
    result["required"].remove("des_off_topic")
    enum = result["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
    assert enum[-1] == "des_21"
    enum.pop()
    return result


def without_item_21(directory):
    """The draft 13 overlay without its description_contract: the S12 rubric, whose prompts
    and wire schemas are the draft 11 bytes. Its pins resolve against the package root."""
    document = json.loads(DRAFT13.read_bytes())
    del document["description_contract"]
    path = directory / "study1-draft13-s12.json"
    path.write_text(json.dumps(document))
    return path
