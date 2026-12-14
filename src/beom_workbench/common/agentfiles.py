"""Where a project keeps its instructions for coding agents — one list for every place that looks for them.

The guide walk skips dot folders, so the files other agent tools keep in their own folder (.cursor/rules, .claude, .github/
instructions …) were never found and a project's rules there were neither handed to the agent nor required to be read.
"""
from __future__ import annotations

from pathlib import Path

from beom_workbench.common import fswalk

# files in the folder they apply to
AGENT_FILES = ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md", ".cursorrules", "CONVENTIONS.md",
               ".windsurfrules", ".clinerules", "copilot-instructions.md")
# single files inside a tool's dot folder
AGENT_NESTED = (".claude/CLAUDE.md", ".github/copilot-instructions.md", ".junie/guidelines.md")
# rule folders of agent tools: every document inside is an instruction for the project that holds the folder
AGENT_RULE_DIRS = (".cursor/rules", ".claude/rules", ".github/instructions", ".clinerules", ".windsurf/rules", ".kiro/steering",
                   ".continue/rules", ".roo/rules")
AGENT_RULE_EXTS = (".md", ".mdc", ".txt")


def agent_files(d: Path) -> list[Path]:
    """the agent instruction files that apply to folder d, in a stable order."""
    out = [d / n for n in AGENT_FILES if (d / n).is_file()]
    out += [d / n for n in AGENT_NESTED if (d / n).is_file()]
    for sub in AGENT_RULE_DIRS:
        rd = d / sub
        if rd.is_dir():
            out += sorted(f for f in fswalk.rglob(rd, "*") if f.is_file() and f.suffix.lower() in AGENT_RULE_EXTS)
    return out


def agent_home(p: Path) -> Path:
    """the folder an instruction file applies to — its own folder, or the folder holding the tool folder it sits in
    (.cursor/rules/api.mdc and .claude/CLAUDE.md apply to the project, not to .cursor/rules or .claude). p is absolute."""
    s = p.as_posix()
    for sub in (*AGENT_RULE_DIRS, *{n.rsplit("/", 1)[0] for n in AGENT_NESTED}):
        i = s.rfind("/" + sub + "/")
        if i >= 0:
            return Path(s[:i])
    return p.parent
