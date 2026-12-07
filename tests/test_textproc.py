"""SPEC section 7: every post-processing rule, in order."""

import pytest

from voiceto import textproc
from voiceto.config import TextConfig
from voiceto.textproc import apply_spoken_dots, process


def cfg(**overrides) -> TextConfig:
    base = {"replacements": {}}
    base.update(overrides)
    return TextConfig(**base)


# 1. strip, 6. capitalise, 7. trailing space


def test_strip_capitalise_and_append_space():
    assert process("  hello world  ", cfg()) == "Hello world "


def test_empty_input_gives_empty_output():
    assert process("   ", cfg()) == ""
    assert process("", cfg()) == ""


def test_capitalise_only_touches_a_leading_letter():
    assert process("42 is the answer", cfg()) == "42 is the answer "
    assert process("'quoted' start", cfg()) == "'quoted' start "


def test_capitalise_can_be_disabled():
    assert process("hello", cfg(auto_capitalise=False)) == "hello "


def test_append_space_can_be_disabled():
    assert process("hello", cfg(append_space=False)) == "Hello"


def test_no_space_after_trailing_newline():
    assert process("hello new line", cfg()) == "Hello\n"
    assert process("hello new paragraph", cfg()) == "Hello\n\n"


# 2. hallucinations, noise tags, empty results


@pytest.mark.parametrize(
    "text",
    [
        "Thank you.", "Thanks for watching.", "you", "Bye.", "THANK YOU",
        "Subtitles by the Amara.org community", " Thank you ",
        "you you you", "Thank you. Thank you.", "Thanks for watching! Thanks for watching!",
    ],
)
def test_hallucination_dropped_when_near_silent(text):
    assert process(text, cfg(), near_silent=True) == ""


def test_single_word_is_dropped_only_when_near_silent():
    assert process("Just", cfg(), near_silent=True) == ""
    assert process("Just.", cfg(), near_silent=True) == ""
    assert process("Just", cfg(), near_silent=False) == "Just "
    assert process("Just do it", cfg(), near_silent=True) == "Just do it "


def test_hallucination_kept_when_clip_was_loud():
    assert process("Thank you.", cfg(), near_silent=False) == "Thank you. "


def test_real_text_kept_when_near_silent():
    assert process("Thank you for the report", cfg(), near_silent=True) == "Thank you for the report "


def test_hallucination_check_runs_before_filler_removal():
    assert textproc.is_hallucination("um")
    assert process("um", cfg(), near_silent=True) == ""
    assert process("um", cfg(remove_fillers=False), near_silent=False) == "Um "


def test_collapse_repeats():
    assert textproc.collapse_repeats("you you you") == "you"
    assert textproc.collapse_repeats("thank you thank you thank you") == "thank you"
    assert textproc.collapse_repeats("one two one two three") == "one two three"
    assert textproc.collapse_repeats("the the cat") == "the cat"


@pytest.mark.parametrize("text", ["[BLANK_AUDIO]", "(silence)", "[Music].", " (inaudible) ", "...", "- -", "?!"])
def test_noise_tags_and_wordless_text_are_dropped_regardless_of_level(text):
    assert process(text, cfg(), near_silent=False) == ""


def test_text_with_only_fillers_becomes_empty_even_when_loud():
    assert process("Hmm.", cfg(), near_silent=False) == ""
    assert process("Um, uh.", cfg(), near_silent=False) == ""


# 3. fillers


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("So, um, I think we should go.", "So, I think we should go. "),
        ("Um, hello there", "Hello there "),
        ("I uh went home", "I went home "),
        ("Erm, yes. Hmm, maybe.", "Yes. maybe. "),
        ("Hello, um.", "Hello. "),
        ("well umm, that's it", "Well that's it "),
        ("it was uh, good", "It was good "),
        ("uh-huh, right", "Uh-huh, right "),
        ("the umbrella is hummingbird", "The umbrella is hummingbird "),
        ("hmm", ""),
    ],
)
def test_fillers_removed_and_punctuation_tidied(raw, expected):
    assert process(raw, cfg()) == expected


def test_fillers_can_be_kept():
    assert process("um, hello", cfg(remove_fillers=False)) == "Um, hello "


def test_tidy_leaves_clean_text_alone():
    assert textproc.remove_fillers("Hello, world. Fine!") == "Hello, world. Fine!"


# 4. voice commands


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("first line new line second line", "First line\nsecond line "),
        ("Hello there. New line. How are you?", "Hello there.\nHow are you? "),
        ("one new paragraph two", "One\n\ntwo "),
        ("Dear Maeve, new paragraph thanks", "Dear Maeve\n\nthanks "),
        ("end here new line", "End here\n"),
        ("the newline character", "The newline character "),
        ("hello there full stop", "Hello there. "),
        ("hello there, full stop.", "Hello there. "),
        ("hello there. Full stop.", "Hello there. "),
        ("is it ready question mark", "Is it ready? "),
        ("is it ready? Question mark.", "Is it ready? "),
        ("is it ready. question mark", "Is it ready? "),
        ("full stop", ""),
        # "period" / "comma" are nouns: only honoured after a comma/full stop
        ("the report is ready, period.", "The report is ready. "),
        ("add milk, comma eggs", "Add milk, comma eggs "),
        ("add milk, comma", "Add milk, "),
        ("add milk comma", "Add milk comma "),
        ("I said period", "I said period "),
        ("over a long period.", "Over a long period. "),
        ("The Victorian period", "The Victorian period "),
        # per line
        ("first full stop new line second question mark", "First.\nsecond? "),
    ],
)
def test_voice_commands(raw, expected):
    assert process(raw, cfg()) == expected


def test_end_marks_are_configurable():
    always = cfg(end_marks=["full stop", "period", "comma", "exclamation mark"])
    assert process("I said period", always) == "I said. "
    assert process("add milk comma", always) == "Add milk, "
    assert process("wow exclamation mark", always) == "Wow! "
    assert process("is it ready question mark", always) == "Is it ready question mark "
    nothing = cfg(end_marks=[])
    assert process("hello full stop", nothing) == "Hello full stop "
    assert process("ready, period.", nothing) == "Ready. "


def test_voice_commands_can_be_disabled():
    assert process("one new line two full stop", cfg(voice_commands=False)) == "One new line two full stop "


def test_fillers_are_removed_before_voice_commands():
    assert process("um new line hi", cfg()) == "Hi "


# 5. replacements


def test_replacements_are_case_insensitive_whole_words():
    c = cfg(replacements={"Mave": "Maeve", "voice to": "VoiceTo"})
    assert process("mave and MAVE met voice to", c) == "Maeve and Maeve met VoiceTo "
    assert process("Maven sent the invoice to", c) == "Maven sent the invoice to "


def test_replacements_run_before_capitalisation():
    assert process("heartwell said hi", cfg(replacements={"heartwell": "Hartwell"})) == "Hartwell said hi "


def test_replacement_keys_with_regex_characters_are_literal():
    assert process("call c++ now", cfg(replacements={"c++": "C++"})) == "Call C++ now "


def test_blank_replacement_keys_are_ignored():
    assert process("hello", cfg(replacements={"  ": "x"})) == "Hello "


# --------------------------------------------------------------------------- spoken dots


@pytest.mark.parametrize(
    "heard, written",
    [
        # the shape Parakeet wrote for synthesized phrases (names changed)
        ("Send it to Alex.heartwell at example.com", "Send it to alex.heartwell@example.com"),
        ("The website is www.bbc.co.uk", "The website is www.bbc.co.uk"),
        ("Have a look at example.com when you get a chance.", "Have a look at example.com when you get a chance."),
        ("We are on version 2.5, and the IP address is 192.168.1.1.",
         "We are on version 2.5, and the IP address is 192.168.1.1."),
        ("Dot com", ".com"),
        ("Sign up at acme.co.uk", "Sign up at acme.co.uk"),
        ("Well dot dot dot I am not sure.", "Well... I am not sure."),
        # spoken dots left as words
        ("When it says like a dot com or dot si", "When it says like a .com or .si"),
        ("Dot co dot uk", ".co.uk"),
        ("Have a look at example dot com when you can.", "Have a look at example.com when you can."),
        ("Go to www dot BBC dot co dot uk slash news", "Go to www.bbc.co.uk slash news"),
        ("Email me at alex at example dot com.", "Email me at alex@example.com."),
        ("My address is alex dot hartwell at example dot co dot uk", "My address is alex.hartwell@example.co.uk"),
        ("Contact sales at acme dot com", "Contact sales@acme.com"),
        ("I saved it as Drawing dot STEP and report dot pdf.", "I saved it as Drawing.step and report.pdf."),
        ("Version 2 dot 5 and 192 dot 168 dot 1 dot 1", "Version 2.5 and 192.168.1.1"),
        # not addresses: left alone
        ("More details at example dot com.", "More details at example.com."),
        ("She wore a polka dot dress.", "She wore a polka dot dress."),
        ("Put a dot on the map.", "Put a dot on the map."),
        ("Meet at the station at 5.", "Meet at the station at 5."),
    ],
)
def test_spoken_dots(heard, written):
    assert apply_spoken_dots(heard) == written


def test_spoken_dots_run_with_the_voice_commands():
    assert process("dot com", TextConfig()) == ".com "
    assert process("um email me at alex at example dot com", TextConfig()) == "Email me at alex@example.com "
    assert process("example dot com", TextConfig(voice_commands=False)) == "Example dot com "


# A surname the engine spells several ways: one row per spelling, added to the defaults as a
# user would (the defaults ship no personal names).
SURNAME = {
    "Artwell": "Hartwell",
    "Hartwall": "Hartwell",
    "Hardwell": "Hartwell",
    "Hartwill": "Hartwell",
    "Heartwell": "Hartwell",
    "Heart's Well": "Hartwell",
    "Heartwel": "Hartwell",
    "Hartwel": "Hartwell",
    "Hartwal": "Hartwell",
}


@pytest.mark.parametrize(
    "heard, written",
    [
        ("My name is Alex Artwell.", "My name is Alex Hartwell. "),
        ("Please send it to the Hartwall family.", "Please send it to the Hartwell family. "),
        ("Hi, it is Alex Hardwell here, just checking in.", "Hi, it is Alex Hartwell here, just checking in. "),
        ("Please send it to the Hartwill family.", "Please send it to the Hartwell family. "),
        ("Hi, it is Alex Heartwell here.", "Hi, it is Alex Hartwell here. "),
        ("The Heart's Well report is in the shared folder.", "The Hartwell report is in the shared folder. "),
        ("Send it to Alex.heartwel at example.com", "Send it to alex.hartwell@example.com "),
        ("Send it to Alex.hartwel at example.com", "Send it to alex.hartwell@example.com "),
        ("Send it to alex dot hartwal at example dot com.", "Send it to alex.hartwell@example.com. "),
    ],
)
def test_replacements_spell_a_surname(heard, written):
    assert process(heard, cfg(replacements=SURNAME | TextConfig().replacements)) == written


@pytest.mark.parametrize(
    "heard, written",
    [
        # Parakeet's spellings of "Claude" for synthesized speech, with the defaults
        ("Clawed code is running in the terminal.", "Claude Code is running in the terminal. "),
        ("Can you open the Cloud Desktop app?", "Can you open the Claude Desktop app? "),
        ("Ask clawed to fix the bug.", "Ask Claude to fix the bug. "),
        ("Claude code is running.", "Claude Code is running. "),
        ("Open the Claude desktop app.", "Open the Claude Desktop app. "),
        ("The cloud backup finished last night.", "The cloud backup finished last night. "),  # a real cloud
        # accepted trade-offs (whole-word replacements cannot see context): remove the row to undo
        ("Our cloud code runs on AWS.", "Our Claude Code runs on AWS. "),
        ("The cat clawed at the door.", "The cat Claude at the door. "),
    ],
)
def test_default_replacements_spell_claude(heard, written):
    assert process(heard, TextConfig()) == written


@pytest.mark.parametrize(
    "heard, written",
    [
        # Parakeet's spellings of AI names for synthesized speech, with the defaults
        ("I asked Chat GPT to summarise the report.", "I asked ChatGPT to summarise the report. "),
        ("Groc is the chatbot from XAI.", "Grok is the chatbot from xAI. "),
        ("Ask Grock what it thinks.", "Ask Grok what it thinks. "),
        ("Did Groc or Claude write this?", "Did Grok or Claude write this? "),
        ("Anthropic makes clod and clod code.", "Anthropic makes Claude and Claude Code. "),
        ("Is GPT-5 better than GPT-40 for coding?", "Is GPT-5 better than GPT-4o for coding? "),
        ("GIT Hub co-pilot suggested the fix.", "GitHub Copilot suggested the fix. "),
        ("GitHub Co-Pilot suggested the fix.", "GitHub Copilot suggested the fix. "),
        ("Deep Seek trained their model cheaply.", "DeepSeek trained their model cheaply. "),
        ("Kwen runs on my laptop.", "Qwen runs on my laptop. "),
        ("VoiceTo uses Quen for the tidy up.", "VoiceTo uses Qwen for the tidy up. "),
        ("Upload the PDF to Notebook LM.", "Upload the PDF to NotebookLM. "),
        ("Whisperflow is a dictation app.", "Wispr Flow is a dictation app. "),
        ("Run the model locally with Olama.", "Run the model locally with Ollama. "),
        ("We built the agent with Lang Chain.", "We built the agent with LangChain. "),
        ("ENVIDIA makes the GPU chips.", "NVIDIA makes the GPU chips. "),
        ("Stable diffusion runs on a local GPU.", "Stable Diffusion runs on a local GPU. "),
        # real words the engine also writes for other things are left alone
        ("Whisper and parakeet are speech models.", "Whisper and parakeet are speech models. "),
        ("Queen runs on my laptop.", "Queen runs on my laptop. "),
        # accepted trade-off, like "clawed": remove the row to undo
        ("A clod of earth.", "A Claude of earth. "),
    ],
)
def test_default_replacements_spell_ai_names(heard, written):
    assert process(heard, TextConfig()) == written


# A product name written in capitals and said as a word: the engine writes the
# word, other spellings or two words (rows added to the defaults, as for the surname).
PRODUCT = {"Orbet": "ORBIT", "Orbit": "ORBIT", "Orbitt": "ORBIT", "Or bit": "ORBIT", "Or bid": "ORBIT"}


@pytest.mark.parametrize(
    "heard, written",
    [
        ("Orbet is open on the second screen.", "ORBIT is open on the second screen. "),
        ("Orbit's search box is at the top.", "ORBIT's search box is at the top. "),
        ("Open ORBITT and start a new project.", "Open ORBIT and start a new project. "),
        ("I asked Orbitt to sort the list.", "I asked ORBIT to sort the list. "),
        ("Can Or bit compare the two proposals?", "Can ORBIT compare the two proposals? "),
        ("I asked Or Bid to sort the list.", "I asked ORBIT to sort the list. "),
        ("The ORBIT window is still open.", "The ORBIT window is still open. "),
    ],
)
def test_replacements_spell_a_product_name(heard, written):
    assert process(heard, cfg(replacements=TextConfig().replacements | PRODUCT)) == written


def test_lowercase_targets_keep_the_capital_of_a_capitalised_match():
    table = {"gonna": "going to", "heartwell": "Hartwell"}
    assert textproc.apply_replacements("I'm gonna be late. Gonna grab lunch first.", table) == (
        "I'm going to be late. Going to grab lunch first."
    )
    assert textproc.apply_replacements("GONNA", table) == "Going to"
    # capitalised targets behave as before
    assert textproc.apply_replacements("heartwell and Heartwell", table) == "Hartwell and Hartwell"
    # a target with capitals of its own is written as given, whatever the match's case
    assert textproc.apply_replacements("XAI, xai and Xai", {"xai": "xAI"}) == "xAI, xAI and xAI"


def test_default_replacements_write_gonna_out_in_full():
    assert process("gonna be five minutes late, sorry.", TextConfig()) == "Going to be five minutes late, sorry. "
    assert process("we're gonna need a bigger box.", TextConfig()) == "We're going to need a bigger box. "
