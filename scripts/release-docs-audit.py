"""Check an OpenMS source tree for documentation gaps a release must not ship with.

Run it against the commit the nightly was built from (the Revision in `FileInfo --help`) and
the tag of the previous release, which must be fetched (a shallow fetch is enough, only trees
are compared):

    git -C OpenMS fetch --depth 1 origin tag v3.6.0      # release/<version> before 3.6.0
    python scripts/release-docs-audit.py --openms OpenMS --base v3.6.0 --report reports/docs-audit.json

Checks, named as in RELEASE-READINESS.md:

  DOC-TOOL-INDEX      every registered TOPP tool is listed once in doc/doxygen/public/TOPP.doxygen
  DOC-TOOL-PAGE       every tool has one `@page TOPP_<Tool>` with @brief and the generated
                      parameter includes (TOPP_<Tool>.cli / TOPP_<Tool>.html)
  DOC-TOOL-CHANGELOG  tools added since the base release are named under 'Major additions:',
                      removed ones under 'Removed:' (before 3.7.0 'New tools:' and 'Removed tools:'),
                      removed tools under the name users knew
  DOC-STALE-TOOLS     removed tools are no longer referenced by the documentation or examples (tools that
                      moved to another repository, MOVED_TOOLS, may be)
  DOC-CLASS-BRIEF     headers added since the base release document their main class
  DOC-CMAKE-OPTIONS   CMake options added since the base release are documented, and removed
                      ones are no longer documented
  DOC-ENV-VARS        environment variables the code reads are documented in the user documentation or
                      on a TOPP tool's page; variables of the system, the C library, OpenMP and BLAS
                      (FOREIGN_ENV) and developer-only switches (DEVELOPER_ENV) are listed apart
  CHANGELOG-LINT      the release section has no duplicated or orphaned bullet text, and each section once;
                      from 3.7.0 on it is a summary: only the blocks in SUMMARY_BLOCKS, flat bullets of
                      at most SUMMARY_BULLET_LINES lines, at most SUMMARY_BLOCK_BULLETS bullets a block
  VERSION-STRINGS     every file that carries the release version agrees

Each check reports what it found; RELEASE-READINESS.md decides which findings block a release.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

DOXYGEN_INPUTS = ["doc/doxygen/public", "doc/doxygen/install", "src/topp",
                  "src/openms_gui/source/VISUAL/APPLICATIONS", "src/openms/include",
                  "src/openms_cli/include", "src/openms_gui/include", "src/openswathalgo/include"]
PUBLIC_INCLUDE_DIRS = ["src/openms/include/OpenMS", "src/openms_cli/include/OpenMS",
                       "src/openms_gui/include/OpenMS", "src/openswathalgo/include/OpenMS"]
# From 3.7.0 on a release section of the CHANGELOG is a summary; the details stay in the PRs.
# "Fixed" is for patch releases, "Known issues" is added at release time.
SUMMARY_FROM = (3, 7, 0)
SUMMARY_BLOCKS = ("Major additions", "Major changes", "Removed", "Fixed", "Known issues")
SUMMARY_BULLET_LINES = 3
SUMMARY_BLOCK_BULLETS = 15
USER_DOC_DIRS = ["doc/doxygen/public", "doc/doxygen/install", "doc/openms/docs", "doc/pyopenms/docs/source",
                 "doc/thermo_raw_mzml.md", "README.md", "src/pyOpenMS/README.md"]
# Pages that exist for GUI applications, which are not TOPP tools and not in the registry.
GUI_PAGES = {"TOPPView", "TOPPAS", "INIFileEditor", "SwathWizard", "FLASHDeconvWizard"}
# Tools that left OpenMS for another repository, which still builds and documents them: the CHANGELOG
# must announce them like removed tools (DOC-TOOL-CHANGELOG), but documentation may name them, e.g.
# to say where they went (DOC-STALE-TOOLS skips them).
MOVED_TOOLS = {"ExecutePipeline": "OpenMS-TOPP-GUI (OpenMS/OpenMS#10844)",
               "ImageCreator": "OpenMS-TOPP-GUI (OpenMS/OpenMS#10844)",
               "MetaProSIP": "OpenMS-MetaProSIP (OpenMS/OpenMS#11036)"}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout


def show(repo, ref, path):
    try:
        return git(repo, "show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return ""


def read(repo, ref, path):
    """A file of the working tree (ref None) or of a commit; "" if it does not exist there, e.g.
    src/openms_gui/CMakeLists.txt after the GUI moved to OpenMS-TOPP-GUI (OpenMS/OpenMS#10844)."""
    if ref is not None:
        return show(repo, ref, path)
    file = repo / path
    return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""


def parse_tools(executables_cmake, gui_cmake):
    """Tool names from either declaration style (3.6: openms_topp_tool(); up to 3.5: set() lists)."""
    tools = set(re.findall(r"openms_topp_tool\(\s*([A-Za-z]\w*)", executables_cmake))
    for text in (executables_cmake, gui_cmake):
        text = re.sub(r"#[^\n]*", "", text)  # comments name categories, not tools
        for block in re.findall(r"set\(\s*(?:TOPP_executables(?:_with_GUIlib)?|UTILS_executables|GUI_TOPP_TOOLS)\b(.*?)\)",
                                text, re.S):
            for token in block.split():
                if re.fullmatch(r"[A-Za-z]\w+", token):
                    tools.add(token)
    return tools


def tool_list(repo, ref):
    return parse_tools(read(repo, ref, "src/topp/executables.cmake"),
                       read(repo, ref, "src/openms_gui/CMakeLists.txt"))


def release_section(changelog, version):
    start = re.search(rf"OpenMS {re.escape(version)}\b[^\n]*", changelog)
    if not start:
        return "", ""
    rest = changelog[start.end():]
    end = re.search(r"^-{20,}\s*\n-{4}\s+OpenMS \d", rest, re.MULTILINE)
    return start.group(0), rest[: end.start()] if end else rest


def doc_files(repo, dirs, suffixes):
    for entry in dirs:
        path = repo / entry
        if path.is_file():
            yield path
        elif path.is_dir():
            for file in path.rglob("*"):
                if file.is_file() and file.suffix in suffixes and "/contrib/" not in str(file):
                    yield file


def check_tools(repo, base):
    head_tools = tool_list(repo, None)
    base_tools = tool_list(repo, base) if base else set()
    index_text = (repo / "doc/doxygen/public/TOPP.doxygen").read_text(encoding="utf-8")
    listed = re.findall(r"@subpage\s+TOPP_(\w+)", index_text)
    pages = {}
    for file in doc_files(repo, DOXYGEN_INPUTS, {".cpp", ".h", ".doxygen"}):
        text = file.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"@page\s+TOPP_(\w+)", text):
            pages.setdefault(match.group(1), []).append((file, text, match.start()))

    index = {"not_listed": sorted(head_tools - set(listed)),
             "listed_but_not_a_tool": sorted(set(listed) - head_tools - GUI_PAGES),
             "listed_twice": sorted({t for t in listed if listed.count(t) > 1})}
    page_problems = {}
    for tool in sorted(head_tools):
        found = pages.get(tool, [])
        problems = []
        if not found:
            problems.append("no @page")
        else:
            if len(found) > 1:
                problems.append("defined in " + ", ".join(str(f.relative_to(repo)) for f, _, _ in found))
            file, text, start = found[0]
            end = text.find("*/", start)
            if "@brief" not in text[start: end if end > 0 else len(text)]:
                problems.append("no @brief in the page's first comment block")
            if f"TOPP_{tool}.cli" not in text:
                problems.append(f"no '@verbinclude TOPP_{tool}.cli' (command-line parameters not shown)")
            if f"TOPP_{tool}.html" not in text:
                problems.append(f"no '@htmlinclude TOPP_{tool}.html' (INI parameters not shown)")
        if problems:
            page_problems[tool] = problems
    return head_tools, base_tools, {"DOC-TOOL-INDEX": index, "DOC-TOOL-PAGE": page_problems}


def summary_block(section, name):
    """The text of a top-level block of a summary section ("Major additions:", "Removed:")."""
    match = re.search(rf"^{re.escape(name)}:[ \t]*\n(.*?)(?=^\S|\Z)", section, re.S | re.M)
    return match.group(1) if match else ""


def check_tool_changelog(added, removed, section):
    # Before 3.7.0 the tools were listed under "TOPP tools:" -> "New tools:" / "Removed tools:";
    # from 3.7.0 on the summary names them under "Major additions:" / "Removed:". Either counts.
    new_tools = re.search(r"^\s*New tools:\s*\n(.*?)(?=^\s*Removed tools:|^\S)", section, re.S | re.M)
    removed_block = re.search(r"^\s*Removed tools:\s*\n(.*?)(?=^\S|^\s{0,2}\S)", section, re.S | re.M)
    new_text = (new_tools.group(1) if new_tools else "") + "\n" + summary_block(section, "Major additions")
    removed_text = (removed_block.group(1) if removed_block else "") + "\n" + summary_block(section, "Removed")
    word = lambda name, text: re.search(rf"\b{re.escape(name)}\b", text) is not None
    return {
        "added_since_base": sorted(added),
        "removed_since_base": sorted(removed),
        "added_not_in_new_tools_list": sorted(t for t in added if not word(t, new_text)),
        "added_not_mentioned_anywhere": sorted(t for t in added if not word(t, section)),
        "removed_not_in_removed_tools_list": sorted(t for t in removed if not word(t, removed_text)),
        "removed_not_mentioned_anywhere": sorted(t for t in removed if not word(t, section)),
    }


def check_stale_tools(repo, removed):
    hits = []
    removed = set(removed) - set(MOVED_TOOLS)
    if not removed:
        return hits
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(removed))) + r")\b")
    dirs = USER_DOC_DIRS + ["share/OpenMS/examples", "src/topp", "src/openms_gui/source/VISUAL/APPLICATIONS"]
    for file in doc_files(repo, dirs, {".md", ".rst", ".doxygen", ".cpp", ".toppas", ".txt", ".ini", ".py", ".html"}):
        for number, line in enumerate(file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for match in pattern.finditer(line):
                hits.append({"file": str(file.relative_to(repo)), "line": number, "tool": match.group(1),
                             "text": line.strip()[:160]})
    return hits


def check_class_briefs(repo, base):
    if not base:
        return {"skipped": "no base release given"}
    added = git(repo, "diff", "--name-status", "--diff-filter=A", base, "HEAD", "--", *PUBLIC_INCLUDE_DIRS)
    headers = [line.split("\t", 1)[1] for line in added.splitlines() if line.endswith(".h")]
    undocumented = []
    for header in headers:
        text = (repo / header).read_text(encoding="utf-8", errors="replace")
        declaration = re.search(r"^\s*(?:template\s*<[^>]*>\s*)?(?:class|struct)\s+(?:OPENMS\w*_DLLAPI\s+)?(\w+)\s*(?:final\s*)?[:{]",
                                text, re.M)
        if not declaration:
            continue  # free functions or enums only; not judged here
        before = text[: declaration.start()].rstrip()
        documented = before.endswith("*/") or re.search(r"(///|//!)[^\n]*$", before) is not None
        internal = "namespace Internal" in text or "namespace detail" in text or "@internal" in text
        if not documented:
            undocumented.append({"header": header, "class": declaration.group(1), "internal": internal})
    return {"added_headers": len(headers), "undocumented_main_class": undocumented}


def cmake_options(text):
    """User-settable options: option() and documented cache entries. A FORCEd or INTERNAL
    cache entry configures a bundled dependency or the build itself and is not a user option."""
    options = set(re.findall(r"^\s*option\(\s*([A-Z][A-Z0-9_]+)", text, re.M))
    for name, rest in re.findall(r"^\s*set\(\s*([A-Z][A-Z0-9_]+)\s+([^)\n]*\bCACHE\b[^)\n]*)", text, re.M):
        if re.search(r"\bCACHE\s+(STRING|BOOL|PATH|FILEPATH)\b", rest) and not re.search(r"\bFORCE\b|\bINTERNAL\b", rest):
            options.add(name)
    return options


def cmake_files(repo, ref):
    if ref is None:
        files = [p for p in [repo / "CMakeLists.txt", *repo.glob("cmake/*.cmake"), *repo.glob("src/*/CMakeLists.txt")]]
        return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files if p.is_file())
    listing = git(repo, "ls-tree", "-r", "--name-only", ref, "--", "CMakeLists.txt", "cmake", "src")
    paths = [p for p in listing.splitlines()
             if p == "CMakeLists.txt" or re.fullmatch(r"cmake/[^/]+\.cmake", p) or re.fullmatch(r"src/[^/]+/CMakeLists\.txt", p)]
    return "\n".join(show(repo, ref, p) for p in paths)


def check_cmake_options(repo, base, docs_text):
    head = cmake_options(cmake_files(repo, None))
    old = cmake_options(cmake_files(repo, base)) if base else set()
    # CMAKE_* are CMake's own variables; options that only point tests at data are for developers.
    added = sorted(o for o in head - old if not o.startswith("CMAKE_"))
    removed = sorted(o for o in old - head if not o.startswith("CMAKE_"))
    # also match the -D<OPTION>=... spelling, where no word boundary precedes the name
    word = lambda name: re.search(rf"(?:(?<![A-Za-z0-9_])|(?<=-D)){name}(?![A-Za-z0-9_])", docs_text) is not None
    test_only = lambda name: "TEST" in name
    return {"added": added, "removed": removed,
            "added_undocumented": [o for o in added if not word(o) and not test_only(o)],
            "added_undocumented_test_options": [o for o in added if not word(o) and test_only(o)],
            "removed_still_documented": [o for o in removed if word(o)]}


# Variables of the operating system or shell; OpenMS reading them needs no documentation.
STANDARD_ENV = {"HOME", "USERPROFILE", "PATH", "PATHEXT", "COLUMNS", "XDG_CONFIG_HOME", "TMPDIR", "TEMP",
                "TMP", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "SHELL", "USER", "USERNAME"}
# Variables that the system, the C library, OpenMP or BLAS define and document; OpenMS reads them
# only to respect what a user set for those (ProSE: LD_PRELOAD to detect Valgrind, GLIBC_TUNABLES
# to keep a user's malloc top pad; TOPPBase: OPENBLAS_NUM_THREADS before limiting OpenBLAS).
FOREIGN_ENV = {"LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
               "DYLD_INSERT_LIBRARIES", "GLIBC_TUNABLES", "MALLOC_ARENA_MAX", "MALLOC_CONF",
               "OPENBLAS_NUM_THREADS", "GOTO_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"}
FOREIGN_PREFIXES = ("OMP_", "KMP_", "GOMP_")
# OpenMS's own switches that exist for tests or debugging, not for users; each with where it is read.
DEVELOPER_ENV = {
    "OPENMS_TRON_ISA": "selects Percolator's TRON kernel (ref, sse2, avx2) for tests (thirdparty/percolator/ssl.cpp)",
}


def tool_page_text(repo):
    """The documentation blocks of the TOPP tool pages (/** @page TOPP_<Tool> ... */), which are user
    documentation: they become the tool's online page that `--help` links to."""
    blocks = []
    for file in (repo / "src/topp").rglob("*.cpp"):
        text = file.read_text(encoding="utf-8", errors="replace")
        blocks += re.findall(r"@page\s+TOPP_\w+.*?\*/", text, re.S)
    return "\n".join(blocks)


def check_env_vars(repo, docs_text):
    docs_text = docs_text + "\n" + tool_page_text(repo)
    names = {}
    for top in ("src/openms", "src/openms_cli", "src/openms_gui", "src/topp", "src/openswathalgo"):
        for file in (repo / top).rglob("*"):
            if file.suffix not in (".cpp", ".h") or "/tests/" in str(file):
                continue
            text = file.read_text(encoding="utf-8", errors="replace")
            found = set(re.findall(r"(?:getenv|qgetenv|qEnvironmentVariable\w*|getEnv\w*)\(\s*\"([A-Z][A-Z0-9_]+)\"", text))
            if re.search(r"getenv|qEnvironmentVariable", text):
                # names looked up through a variable, e.g. a loop over {"OPENMS_TOOL_REGISTRY_PATH", ...}
                found |= set(re.findall(r"\"(OPENMS_[A-Z0-9_]+|[A-Z]+_PATH|DOTNET_[A-Z_]+)\"", text))
            for name in found:
                names.setdefault(name, set()).add(str(file.relative_to(repo)))
    result = {}
    for name, files in sorted(names.items()):
        if name in STANDARD_ENV:
            continue
        entry = {"read_in": sorted(files)[:3], "documented": re.search(rf"\b{name}\b", docs_text) is not None}
        if name in FOREIGN_ENV or name.startswith(FOREIGN_PREFIXES):
            entry["foreign"] = True
        if name in DEVELOPER_ENV:
            entry["developer_only"] = DEVELOPER_ENV[name]
        result[name] = entry
    return result


def undocumented_env(report):
    """The variables E7 asks to be documented: OpenMS's own, user-facing ones."""
    return [n for n, v in report.items() if not (v["documented"] or v.get("foreign") or v.get("developer_only"))]


def check_summary(section):
    """Whether a release section is the short summary users read before an upgrade."""
    blocks, unexpected, nested, bullets = {}, [], [], []
    block, bullet = None, None
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped:
            bullet = None
            continue
        heading = re.match(r"^\s*([A-Z][\w ]*):$", line)
        if heading:
            block, bullet = heading.group(1), None
            if block in SUMMARY_BLOCKS:
                blocks.setdefault(block, 0)
            else:
                unexpected.append(block)
            continue
        if stripped.startswith("- "):
            if len(line) - len(line.lstrip()) > 2:
                nested.append(stripped[:100])
            bullet = [stripped]
            if block in blocks:
                blocks[block] += 1
            if block is not None:
                bullets.append(bullet)
        elif bullet is not None:
            bullet.append(stripped)
    return {"blocks": blocks, "unexpected_headings": sorted(set(unexpected)), "nested_bullets": nested,
            "long_bullets": [" ".join(b)[:100] for b in bullets if len(b) > SUMMARY_BULLET_LINES],
            "crowded_blocks": {name: n for name, n in blocks.items() if n > SUMMARY_BLOCK_BULLETS}}


def check_changelog(heading, section, version=None):
    bullets, current = [], None
    for line in section.splitlines():
        stripped = line.strip()
        if re.match(r"^- ", stripped):
            current = [stripped[2:]]
            bullets.append(current)
        elif stripped and current is not None and not stripped.endswith(":"):
            current.append(stripped)
        else:
            current = None
    texts = [" ".join(b) for b in bullets]
    seen, duplicated = {}, []
    for text in texts:
        key = re.sub(r"\W+", " ", text[:120]).lower()
        if len(key) > 40 and key in seen:
            duplicated.append(text[:160])
        seen[key] = True
    # A continuation line that starts in lower case right after a line that closed a sentence
    # is usually the tail of an edited bullet left behind, e.g. "the registry check (#10216)."
    # A sentence may start with a parameter or option name, which stays in lower case
    # ("preprocessing:window_mower:movetype 'jump' reproduces ... (#10526).").
    orphan_lines, previous = [], ""
    for line in section.splitlines():
        stripped = line.strip()
        if (re.match(r"^\s{4,}[a-z]", line) and not stripped.startswith("- ")
                and not re.search(r"[:_]", stripped.split()[0])
                and re.search(r"(\.|\.\)|\(#\d+(, #\d+)*\)\.)$", previous.strip())
                and re.search(r"\(#\d+(, #\d+)*\)\.?$", stripped)):
            orphan_lines.append(stripped[:120])
        previous = line if stripped else ""
    # Each section ("OpenMS Library:", "TOPP tools:", ...) once per release; a second one is
    # usually what a merge left behind, and its entries are missed where readers look.
    headings = [line.strip() for line in section.splitlines() if re.match(r"^[A-Z][\w ]*:$", line)]
    repeated = sorted({h for h in headings if headings.count(h) > 1})
    numbers = tuple(int(n) for n in re.findall(r"\d+", version or "")[:3])
    summary = check_summary(section)
    summary["required"] = numbers >= SUMMARY_FROM
    summary["is_summary"] = bool(set(summary["blocks"]) - {"Known issues"}) and not summary["unexpected_headings"]
    summary["problems"] = summary["required"] and (not summary["is_summary"] or bool(
        summary["nested_bullets"] or summary["long_bullets"] or summary["crowded_blocks"]))
    return {"heading": heading.strip(), "under_development": "under development" in heading.lower(),
            "bullets": len(texts), "lines": sum(1 for line in section.splitlines() if line.strip()),
            "duplicated_bullets": duplicated,
            "suspicious_short_continuation_lines": orphan_lines, "repeated_sections": repeated,
            "summary": summary}


def check_versions(repo, expected):
    def grab(path, pattern):
        file = repo / path
        if not file.is_file():
            return None
        match = re.search(pattern, file.read_text(encoding="utf-8", errors="replace"), re.M)
        return match.group(1) if match else None

    cmake = repo / "CMakeLists.txt"
    parts = [re.search(rf'OPENMS_PACKAGE_VERSION_{p} "(\d+)"', cmake.read_text()).group(1)
             for p in ("MAJOR", "MINOR", "PATCH")]
    found = {
        "CMakeLists.txt (OPENMS_PACKAGE_VERSION)": ".".join(parts),
        "src/pyOpenMS/pyproject.toml": grab("src/pyOpenMS/pyproject.toml", r'^version\s*=\s*"([^"]+)"'),
        "vcpkg.json (version-string)": grab("vcpkg.json", r'"version-string"\s*:\s*"([^"]+)"'),
        "doc/openms/docs/conf.py (release)": grab("doc/openms/docs/conf.py", r"^release\s*=\s*['\"]([^'\"]+)"),
        "doc/pyopenms/docs/source/conf.py (version)": grab("doc/pyopenms/docs/source/conf.py", r"^version\s*=\s*['\"]([^'\"]+)"),
        "CHANGELOG (first release heading)": grab("CHANGELOG", r"OpenMS (\d+\.\d+\.\d+)"),
    }
    expected = expected or found["CMakeLists.txt (OPENMS_PACKAGE_VERSION)"]
    return {"expected": expected, "found": found,
            "mismatched": {k: v for k, v in found.items() if v is not None and v != expected}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--openms", required=True, help="OpenMS source checkout (the nightly's commit)")
    parser.add_argument("--base", help="previous release tag, e.g. v3.6.0 or, before 3.6.0, release/3.5.0 (must be fetched)")
    parser.add_argument("--version", help="release being prepared; default: the CMakeLists.txt version")
    parser.add_argument("--report", default="reports/docs-audit.json")
    args = parser.parse_args()
    repo = Path(args.openms).resolve()

    versions = check_versions(repo, args.version)
    version = versions["expected"]
    heading, section = release_section((repo / "CHANGELOG").read_text(encoding="utf-8"), version)
    docs_text = "\n".join(f.read_text(encoding="utf-8", errors="replace")
                          for f in doc_files(repo, USER_DOC_DIRS, {".md", ".rst", ".doxygen", ".txt"}))

    head_tools, base_tools, tool_checks = check_tools(repo, args.base)
    added, removed = head_tools - base_tools, (base_tools - head_tools) if args.base else set()
    report = {
        "openms": str(repo), "commit": git(repo, "rev-parse", "HEAD").strip(), "base": args.base,
        "version": version, "registered_tools": len(head_tools),
        **tool_checks,
        "DOC-TOOL-CHANGELOG": check_tool_changelog(added, removed, section) if args.base else {"skipped": "no base"},
        "DOC-STALE-TOOLS": check_stale_tools(repo, removed),
        "DOC-CLASS-BRIEF": check_class_briefs(repo, args.base),
        "DOC-CMAKE-OPTIONS": check_cmake_options(repo, args.base, docs_text) if args.base else {"skipped": "no base"},
        "DOC-ENV-VARS": check_env_vars(repo, docs_text),
        "CHANGELOG-LINT": check_changelog(heading, section, version),
        "VERSION-STRINGS": versions,
    }
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, indent=1), encoding="utf-8")

    index = report["DOC-TOOL-INDEX"]
    print(f"OpenMS {version} at {report['commit'][:10]} vs {args.base}: {len(head_tools)} registered tools")
    print(f"DOC-TOOL-INDEX      not listed {index['not_listed']}, not a tool {index['listed_but_not_a_tool']}, "
          f"twice {index['listed_twice']}")
    print(f"DOC-TOOL-PAGE       {len(report['DOC-TOOL-PAGE'])} tools with incomplete pages")
    for tool, problems in report["DOC-TOOL-PAGE"].items():
        print(f"    {tool}: {'; '.join(problems)}")
    if args.base:
        tc = report["DOC-TOOL-CHANGELOG"]
        print(f"DOC-TOOL-CHANGELOG  added {tc['added_since_base']}")
        print(f"                    removed {tc['removed_since_base']}")
        print(f"                    added but not under 'Major additions'/'New tools': {tc['added_not_in_new_tools_list']}")
        print(f"                    removed but not under 'Removed'/'Removed tools': {tc['removed_not_in_removed_tools_list']}")
    stale = report["DOC-STALE-TOOLS"]
    print(f"DOC-STALE-TOOLS     {len(stale)} references to removed tools")
    for hit in stale[:15]:
        print(f"    {hit['file']}:{hit['line']} {hit['tool']}")
    cb = report["DOC-CLASS-BRIEF"]
    if "undocumented_main_class" in cb:
        public_missing = [c for c in cb["undocumented_main_class"] if not c["internal"]]
        print(f"DOC-CLASS-BRIEF     {len(public_missing)} of {cb['added_headers']} new headers lack a class comment")
    if args.base:
        co = report["DOC-CMAKE-OPTIONS"]
        print(f"DOC-CMAKE-OPTIONS   new undocumented {co['added_undocumented']}; removed but documented {co['removed_still_documented']}")
    env = report["DOC-ENV-VARS"]
    print(f"DOC-ENV-VARS        undocumented {undocumented_env(env)}; "
          f"foreign {sorted(k for k, v in env.items() if v.get('foreign'))}; "
          f"developer-only {sorted(k for k, v in env.items() if v.get('developer_only'))}")
    cl = report["CHANGELOG-LINT"]
    print(f"CHANGELOG-LINT      '{cl['heading']}': {cl['bullets']} bullets, {len(cl['duplicated_bullets'])} duplicated, "
          f"{len(cl['suspicious_short_continuation_lines'])} orphaned lines, sections twice: {cl['repeated_sections']}")
    sm = cl["summary"]
    print(f"                    {cl['lines']} lines; summary {'required' if sm['required'] else 'not required'}: "
          f"blocks {sm['blocks']}, other headings {sm['unexpected_headings']}, nested bullets {len(sm['nested_bullets'])}, "
          f"bullets over {SUMMARY_BULLET_LINES} lines {len(sm['long_bullets'])}, crowded blocks {sm['crowded_blocks']}")
    print(f"VERSION-STRINGS     expected {version}; mismatched {versions['mismatched']}")
    print(f"report: {args.report}")


if __name__ == "__main__":
    sys.exit(main())
