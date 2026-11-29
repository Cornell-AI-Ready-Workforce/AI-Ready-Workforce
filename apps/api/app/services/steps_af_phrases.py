"""The past-tense "you" phrase of each tiered draft 13 step, for the L533 Adaptive Flexibility line.

The L533 line reads "In this task you X and Y. In Task 1 you did neither." or "In this task you
X. In Task 1 you did not." Each phrase is X: plain words in the person's voice, true to what
the step's question checks. A test checks that every tiered step of every shipped binding has
a phrase.
"""

AF_PHRASES: dict[str, str] = {
    "des_1": "wrote an instruction of your own",
    "des_2": "said in your own words what a file was for or who would read it",
    "des_3": "asked for content the brief did not give",
    "des_6": "set the form or style of a file",
    "des_10": "said what to take from a named source",
    "des_11": "set the steps or the order of the work",
    "des_13": "told the AI how to work with you",
    "des_16": "set a rule, a limit or something to leave out",
    "des_20": "named a detail a file had to hold",
    "del_5": "reassigned a step the AI could not do",
    "del_6": "decided an open choice yourself",
    "del_9": "handed an open choice to the AI with a rule or source to decide it by",
    "del_10": "made a decision on something the AI found",
    "del_11": "told the AI which part of its draft the next piece of work should use",
    "dis_1": "asked whether something the AI said was true or where it came from",
    "dis_2": "said whether a named part of the AI's work fit the task",
    "dis_3": "asked the AI to fix the form, length, tone or style of its work",
    "dis_4": "gave a reason when you rejected, corrected, chose among or criticised the AI's work",
    "dis_12": "asked the AI to change the content of its work",
    "dis_8": "raised an issue about a key detail",
    "dis_9": "followed through on an issue you raised",
    "dis_10": "followed through on every issue you raised",
    "dis_13": "fixed a key detail by hand in the final work",
    "dis_14": "changed the content of the AI's work by hand",
    "dil_1": "checked a key detail",
    "dil_2": "asked for a check of a draft for errors",
    "dil_4": "took out content that must not be shared",
    "dil_6": "opened the final version of a file the AI changed",
    "dil_7": "opened the final version of every file the AI changed",
    "dil_8": "improved a file by hand after the AI's last change",
    "dil_9": "checked a key detail against a source",
}
# L534: each weaker step nests in the stronger one. When both are new, the card names only the stronger.
NESTED_IN = {"dis_9": "dis_10", "dil_6": "dil_7", "dil_1": "dil_9"}
