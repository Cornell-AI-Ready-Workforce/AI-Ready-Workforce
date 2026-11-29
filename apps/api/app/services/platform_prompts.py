"""Platform-authored workspace prompts shared by admission and scoring."""

# The Study 1 starter. Those sessions get rescored, so admission keeps it.
STUDY_1_STARTER = "Read every source file and briefly describe each one in 1-2 sentences"

PLATFORM_AUTHORED_PROMPTS = [
    STUDY_1_STARTER,
    # The current starter (L346): the participant attaches the sources first.
    "Briefly describe each attached source in 1-2 sentences",
]
