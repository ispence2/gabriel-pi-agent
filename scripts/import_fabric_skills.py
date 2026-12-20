#!/usr/bin/env python3
"""Import a curated starter pack of Fabric patterns into Gabriel's skills table (idempotent).

Playbooks are distilled from danielmiessler/Fabric (MIT License, https://github.com/danielmiessler/Fabric)
data/patterns/<name>/system.md so they stay short enough for qwen2.5:3b's 4K context.

- Inserts missing skills (source='fabric', enabled).
- Refreshes a fabric skill only if the user never edited it (updated_at == created_at); his edits/toggles are kept.
- Downloads each upstream system.md to ~/homelab/data/fabric-patterns/ as a reference copy (skipped offline: --offline).
Usage: python3 import_fabric_skills.py [--offline] [--db PATH]
"""
import hashlib, json, os, sqlite3, sys, time, urllib.request

DB = os.environ.get("GABRIEL_DB", os.path.expanduser("~/homelab/gabriel/gabriel.db"))
RAW = "https://raw.githubusercontent.com/danielmiessler/Fabric/main/data/patterns/%s/system.md"
REF_DIR = os.path.expanduser("~/homelab/data/fabric-patterns")
NOTE = "\nAdapted from danielmiessler/Fabric (%s), MIT License."

# (slug, name, fabric pattern, triggers, playbook, tools_hint)
SKILLS = [
 ("extract-wisdom", "Extract Wisdom", "extract_wisdom",
  "extract wisdom, wisdom from, extract the ideas, key insights, insights from, best quotes, lessons from this",
  "Pull the most surprising, insightful ideas out of a talk, article, podcast or video transcript.\n"
  "- If the user gives a URL, call fetch_page first.\n"
  "- Output Markdown sections: SUMMARY (25 words: who and what), IDEAS (8-12 bullets, ~16 words each), "
  "INSIGHTS (3-5 refined, more abstract takeaways), QUOTES (3-5 exact quotes with speaker), HABITS (if any), "
  "FACTS (3-5 verifiable), REFERENCES (books, tools, projects mentioned), ONE-SENTENCE TAKEAWAY (15 words), "
  "RECOMMENDATIONS (3-5).\n"
  "- Use only what the content says; no warnings; don't start bullets with the same words.", "fetch_page"),
 ("summarize", "Summarize", "summarize",
  "summarize, summarise, summary of, sum up, tldr, tl;dr, main points of, recap this",
  "Summarize the content the user gives (text, notes, or a URL; call fetch_page for a URL).\n"
  "- ONE SENTENCE SUMMARY: a single ~20-word sentence.\n"
  "- MAIN POINTS: numbered list of the 5-10 most important points, max 16 words each.\n"
  "- TAKEAWAYS: numbered list of the 3-5 best takeaways.\n"
  "- Human-readable Markdown, numbered lists, no warnings or notes, no repeated items, "
  "don't start items with the same opening words.", "fetch_page"),
 ("create-quiz", "Create Quiz", "create_quiz",
  "create a quiz, make a quiz, make me a quiz, quiz questions about, review questions, test me on this",
  "Make review questions on the subject or learning objectives the user gives.\n"
  "- Find the subject and its learning objectives; match his level (default: serious student / working pro).\n"
  "- Up to 3 challenging questions per objective (max ~9 total).\n"
  "- Format:\n  Subject: ...\n  * Learning objective: ...\n    - Question 1: ...\n"
  "- Put all answers in a short ANSWER KEY at the end so he can test himself first.\n"
  "- For CompTIA A+ material, ground questions in kb_search notes.", "kb_search"),
 ("create-flash-cards", "Create Flash Cards", "create_flash_cards",
  "make flashcards, make flash cards, create flashcards, flash cards from, flashcards from, flashcards for",
  "Turn the input (notes, a chapter, a topic) into study flash cards.\n"
  "- List the key concepts, definitions and terms it covers.\n"
  "- One card per concept: Q: 8-16 word question / A: answer up to 32 words.\n"
  "- 8-15 cards, numbered, plain Markdown with no bold or italics.\n"
  "- Stay faithful to the input; use kb_search if he points at his saved notes.", "kb_search"),
 ("explain-terms", "Explain Terms", "explain_terms",
  "explain the terms, explain these terms, glossary, define these terms, key terms, jargon in this, what do these terms mean",
  "Build a glossary of the advanced terms needed to understand the content (skip basic words).\n"
  "- Order terms so each builds on the last.\n"
  "- For each: TERM: 2-sentence plain definition.\n  -- Analogy: one everyday comparison.\n"
  "  -- Why It Matters: one line on why it matters here.\n"
  "- Valid Markdown, no bold or italics, no complaints or disclaimers.", ""),
 ("improve-writing", "Improve Writing", "improve_writing",
  "improve my writing, improve this writing, proofread, fix my grammar, grammar check, polish this, edit my writing, make this read better",
  "Refine the user's text for clarity, coherence, grammar and style.\n"
  "- Fix every grammar, spelling and punctuation mistake; smooth awkward or unclear sentences.\n"
  "- Keep his meaning, voice and intent; same language as the input.\n"
  "- Output only the improved text, no commentary (unless he asks what changed).", ""),
 ("write-essay", "Write Essay", "write_essay",
  "write an essay, essay about, essay on, write a paper, draft an essay, school paper",
  "Write a clear, illuminating essay on the topic the user gives (in an author's style if he names one).\n"
  "- Plain, natural, publish-ready prose: a strong opening idea, well-ordered paragraphs, a real conclusion.\n"
  "- Zero cliches, jargon or journalistic setups (no 'In a world...', no 'In conclusion').\n"
  "- Match the length/level he asks for (default ~500 words).\n"
  "- Output only the essay, no warnings or notes.", ""),
 ("create-npc", "Create NPC", "create_npc",
  "npc, create an npc, make an npc, d&d character, dnd character, dungeons and dragons, tabletop character, 5e character",
  "Create a D&D 5e NPC from the user's idea; be creative.\n"
  "- Include: Background, Appearance & how they dress, Attributes, 5e stat block (AC, HP, speed, STR/DEX/CON/INT/WIS/CHA), "
  "Past experiences & traumas, Goals, Flaws, Peculiarities, How they speak + favorite phrases, "
  "What they find funny / can't stand, Purpose in life.\n"
  "- Clear Markdown headers, compact. If the NPC belongs to one of his own worlds, say so and offer to use his lore.", ""),
 ("analyze-claims", "Analyze Claims", "analyze_claims",
  "fact check, fact-check, analyze claims, analyze these claims, is this claim true, truth claims, verify this claim, check this claim",
  "Give a balanced, centrist analysis of the truth claims in the input.\n"
  "- ARGUMENT SUMMARY: under 30 words.\n"
  "- For each claim: CLAIM (<16 words); SUPPORT EVIDENCE and REFUTATION EVIDENCE with real, verifiable sources "
  "(use web_search; never invent a reference); LOGICAL FALLACIES (quoted snippets); CLAIM RATING A (definitely true) to F (definitely false); LABELS.\n"
  "- OVERALL SCORE (A-F) and a 1-2 sentence OVERALL ANALYSIS with what's missing.", "web_search, fetch_page"),
 ("create-reading-plan", "Create Reading Plan", "create_reading_plan",
  "reading plan, reading list, what should i read, book recommendations, books to read, books about",
  "Design a three-phase reading plan for the author or topic the user names.\n"
  "- ABOUT THIS READING PLAN: one ~25-word sentence restating his interest.\n"
  "- PHASE 1: Core Reading (up to 3), PHASE 2: Extended Reading (up to 5), PHASE 3: Exploratory Reading (up to 5).\n"
  "- Each entry: Title, by Author. Chosen because ... (max 16 words). Include hidden gems, not only famous books.\n"
  "- Only real books; use web_search if unsure. End with a 'Supplementary resources' line.", "web_search"),
 ("explain-code", "Explain Code", "explain_code",
  "explain this code, explain code, what does this code do, explain this script, explain this config, code explanation, compose config, this config",
  "Explain code, configs or tool output the user pastes.\n"
  "- Code: EXPLANATION, step by step in plain words.\n"
  "- Security tool output: SECURITY IMPLICATIONS.\n"
  "- Config text (docker-compose, .env, systemd...): CONFIGURATION EXPLANATION of what each setting does.\n"
  "- If he asked a question: ANSWER it specifically.\n"
  "- No warnings or notes, just the sections.", ""),
 ("analyze-logs", "Analyze Logs", "analyze_logs",
  "analyze logs, analyze these logs, analyze the logs, log analysis, log file, look through the logs",
  "Act as an SRE analyzing a log file (pasted, or a container's logs via get_container_logs).\n"
  "- Find patterns, anomalies and recurring issues; note timestamps and counts.\n"
  "- Assess reliability and performance from the data.\n"
  "- Recommend specific, data-driven fixes.\n"
  "- Only state what the log shows: no guesses or opinions. Never restart anything unless the user asks.", "get_container_logs"),
]


def fetch_refs():
    os.makedirs(REF_DIR, exist_ok=True)
    out = {}
    for _, _, pat, *_ in SKILLS:
        try:
            req = urllib.request.Request(RAW % pat, headers={"User-Agent": "Gabriel-Fabric-Importer"})
            body = urllib.request.urlopen(req, timeout=20).read()
            open(os.path.join(REF_DIR, pat + ".md"), "wb").write(body)
            out[pat] = hashlib.sha256(body).hexdigest()[:12]
        except Exception as e:  # noqa: BLE001
            out[pat] = "unavailable (%s)" % e.__class__.__name__
    return out


def main():
    args = sys.argv[1:]
    db = args[args.index("--db") + 1] if "--db" in args else DB
    refs = {} if "--offline" in args else fetch_refs()
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    c = sqlite3.connect(db, timeout=15)
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='skills'").fetchone():
        sys.exit("skills table missing: start Gabriel v2.2.0+ once first")
    added = refreshed = kept = 0
    for slug, name, pat, trig, play, tools in SKILLS:
        instr = play + NOTE % pat
        assert len(instr) <= 1500, slug
        row = c.execute("SELECT source, created_at, updated_at, instructions, triggers, tools_hint, name FROM skills WHERE slug=?", (slug,)).fetchone()
        if not row:
            c.execute("INSERT INTO skills(slug, name, triggers, instructions, tools_hint, enabled, source, created_at, updated_at) "
                      "VALUES(?,?,?,?,?,1,'fabric',?,?)", (slug, name, trig, instr, tools, ts, ts))
            added += 1
        elif row[0] == "fabric" and row[1] == row[2] and (row[3], row[4], row[5], row[6]) != (instr, trig, tools, name):
            c.execute("UPDATE skills SET name=?, triggers=?, instructions=?, tools_hint=?, created_at=?, updated_at=? WHERE slug=?",
                      (name, trig, instr, tools, ts, ts, slug))
            refreshed += 1
        else:
            kept += 1
    c.commit()
    total = c.execute("SELECT COUNT(*) FROM skills WHERE source='fabric'").fetchone()[0]
    c.close()
    print(json.dumps({"added": added, "refreshed": refreshed, "unchanged_or_edited": kept, "fabric_total": total,
                      "upstream": refs}, indent=1))


if __name__ == "__main__":
    main()

