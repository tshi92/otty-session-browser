"""Integration tests for sessions.py: each test runs the script as a subprocess against a fake HOME
holding fake Claude transcripts, the way the Otty panel runs it.

    python3 -m unittest discover -s tests
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "skills", "otty-session-browser", "scripts", "sessions.py")

SID_REPO = "11111111-1111-1111-1111-111111111111"   # launched from ~, edits ~/repo (a git repo)
SID_NOTES = "22222222-2222-2222-2222-222222222222"  # launched in ~/Downloads/notes
SID_PASTE = "33333333-3333-3333-3333-333333333333"  # first prompt is pasted text


def record(**fields):
    # Claude writes compact JSON; sessions.py relies on that when it regex-scans raw lines.
    return json.dumps(fields, separators=(",", ":"), ensure_ascii=False)


def user(text, cwd, ts):
    return record(type="user", message={"role": "user", "content": text}, cwd=cwd, timestamp=ts)


def edit(path, ts):
    block = {"type": "tool_use", "id": "toolu_1", "name": "Edit", "input": {"file_path": path}}
    return record(type="assistant", message={"role": "assistant", "content": [block]}, timestamp=ts)


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.repo = os.path.join(self.home, "repo")
        self.notes = os.path.join(self.home, "Downloads", "notes")
        os.makedirs(os.path.join(self.repo, ".git"))
        os.makedirs(self.notes)
        project_dir = os.path.join(self.home, ".claude", "projects", "-fake")
        os.makedirs(project_dir)
        self.write(project_dir, SID_REPO, [
            user("fix the flaky upload test", self.home, "2026-11-01T10:00:00Z"),
            edit(os.path.join(self.repo, "src", "upload.py"), "2026-11-01T10:01:00Z"),
        ])
        self.write(project_dir, SID_NOTES, [
            user("summarise the banana paper", self.notes, "2026-11-02T10:00:00Z"),
        ])
        self.write(project_dir, SID_PASTE, [
            user("<pasted_content>log line one</pasted_content> why does this fail", self.home,
                 "2026-11-03T10:00:00Z"),
        ])
        self.env = {**os.environ, "HOME": self.home, "CH_LANG": "en",
                    "CLAUDE_CONFIG_DIR": os.path.join(self.home, ".claude"),
                    "CH_CACHE_DIR": os.path.join(self.home, "cache"),
                    "CH_TAGS_FILE": os.path.join(self.home, "tags.json")}
        for key in ("FZF_QUERY", "CH_LIVE", "CH_DAYS"):
            self.env.pop(key, None)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def write(folder, sid, lines):
        with open(os.path.join(folder, sid + ".jsonl"), "w") as fh:
            fh.write("\n".join(lines) + "\n")

    def run_script(self, *args, query=None, **extra_env):
        env = dict(self.env, **extra_env)
        if query is not None:
            env["FZF_QUERY"] = query
        out = subprocess.run([sys.executable, "-I", SCRIPT, *args], env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def listed(self, *args, query=None, **extra_env):
        return [line.split("\t")[0] for line in self.run_script("list", *args, query=query, **extra_env).splitlines()]

    def tags(self):
        with open(self.env["CH_TAGS_FILE"]) as fh:
            return json.load(fh)

    # ------------------------------------------------------------ projects

    def test_session_started_from_home_is_listed_under_the_repo_it_edited(self):
        self.assertEqual(self.listed(self.repo), [SID_REPO])

    def test_resume_directory_stays_the_launch_directory(self):
        self.assertEqual(self.run_script("cwd", SID_REPO).strip(), self.home)

    def test_preview_names_the_inferred_project(self):
        self.assertIn("~/repo", self.run_script("preview", SID_REPO))

    # ------------------------------------------------------------ search

    def test_query_matches_words_that_only_appear_in_prompts(self):
        self.assertEqual(self.listed("--all", query="banana"), [SID_NOTES])

    def test_every_query_word_must_match(self):
        self.assertEqual(self.listed("--all", query="banana upload"), [])

    def test_preview_shows_the_prompts_matching_the_query(self):
        preview = self.run_script("preview", SID_NOTES, "banana")
        self.assertIn("Matching prompts", preview)
        self.assertIn("banana paper", preview)

    def test_prompt_starting_with_pasted_text_is_kept(self):
        self.assertEqual(self.listed("--all", query="why does this fail"), [SID_PASTE])

    # ------------------------------------------------------------ running marker

    def test_session_listed_in_ch_live_is_marked_running(self):
        rows = self.run_script("list", "--all", CH_LIVE=SID_NOTES).splitlines()
        marked = [row.split("\t")[0] for row in rows if "running" in row]
        self.assertEqual(marked, [SID_NOTES])

    def test_live_reads_session_and_pane_ids_from_otty_pane_list(self):
        panes = {"data": [{"id": "p_1", "agent_session_id": SID_REPO}, {"id": "p_2", "agent": ""}]}
        out = subprocess.run([sys.executable, "-I", SCRIPT, "live"], input=json.dumps(panes), env=self.env,
                             capture_output=True, text=True).stdout
        self.assertEqual(out.splitlines(), [f"{SID_REPO}\tp_1"])

    # ------------------------------------------------------------ tags

    def test_tag_query_finds_sessions_outside_the_current_folder(self):
        self.run_script("tags-add", SID_REPO, "Research")
        self.assertEqual(self.listed(self.notes, query="#res"), [SID_REPO])

    def test_hash_alone_lists_every_tagged_session(self):
        self.run_script("tags-add", SID_REPO, "a")
        self.run_script("tags-add", SID_NOTES, "b")
        self.assertEqual(sorted(self.listed("--all", query="#")), sorted([SID_REPO, SID_NOTES]))

    def test_tags_are_normalised_and_add_does_not_remove(self):
        self.run_script("tags-add", SID_REPO, "#Deep Work")
        self.run_script("tags-add", SID_REPO, "deep-work")
        self.assertEqual(self.tags()["sessions"], {SID_REPO: ["deep-work"]})

    def test_toggle_removes_a_tag_the_session_already_has(self):
        self.run_script("tags-add", SID_REPO, "x", "y")
        self.run_script("tags-toggle", SID_REPO, "x")
        self.assertEqual(self.tags()["sessions"], {SID_REPO: ["y"]})

    def test_tag_list_puts_the_sessions_own_tags_first_newest_first(self):
        self.run_script("tags-add", SID_NOTES, "other")
        self.run_script("tags-add", SID_REPO, "old", "new")
        order = [line.split("\t")[0] for line in self.run_script("tags-list", SID_REPO).splitlines()]
        self.assertEqual(order, ["new", "old", "other"])

    def test_colour_is_saved_by_name_and_unknown_names_are_ignored(self):
        self.run_script("tags-add", SID_REPO, "ci")
        self.run_script("tags-setcolor", "ci", "blue")
        self.run_script("tags-setcolor", "ci", "not-a-colour")
        self.assertEqual(self.tags()["colors"], {"ci": "blue"})
        self.run_script("tags-setcolor", "ci", "auto")
        self.assertEqual(self.tags()["colors"], {})

    def test_tagged_title_is_drawn_in_the_tag_colour(self):
        self.run_script("tags-add", SID_REPO, "ci")
        self.run_script("tags-setcolor", "ci", "blue")  # 256-colour index 33
        row = self.run_script("list", "--all", query="#ci")
        self.assertIn("\033[38;5;33mfix the flaky upload test", row)

    def test_recoloured_tag_stays_listed_after_its_last_use_is_removed(self):
        self.run_script("tags-add", SID_REPO, "ci")
        self.run_script("tags-setcolor", "ci", "red")
        self.run_script("tags-toggle", SID_REPO, "ci")
        self.assertEqual([line.split("\t")[0] for line in self.run_script("tags-list", SID_REPO).splitlines()],
                         ["ci"])

    # ------------------------------------------------------------ cache

    def test_concurrent_index_rebuilds_all_return_the_full_list(self):
        procs = [subprocess.Popen([sys.executable, "-I", SCRIPT, "list", "--all"], env=self.env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
        results = [p.communicate() for p in procs]
        for out, err in results:
            self.assertEqual(len(out.splitlines()), 3, err)
        self.assertEqual([f for f in os.listdir(self.env["CH_CACHE_DIR"]) if f.endswith(".tmp")], [])

    def test_unwritable_cache_does_not_empty_the_list(self):
        open(os.path.join(self.home, ".cache"), "w").close()  # ~/.cache is a file: the default cache dir can't exist
        self.env.pop("CH_CACHE_DIR")
        self.assertEqual(len(self.listed("--all")), 3)


if __name__ == "__main__":
    unittest.main()
