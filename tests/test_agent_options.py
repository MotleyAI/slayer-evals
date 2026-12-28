"""Hermetic Claude session options, sanitized SLayer env, profiles and `submit_answer`."""

import datetime as dt
import json
import shutil
from pathlib import Path

import pytest

import slayer_evals.agents as agents_module
import slayer_evals.agents.claude as claude_module
from slayer_evals.agents.claude import (
    EXACT_ANSWER_SENTENCE,
    JSON_RESULTS_SENTENCE,
    SLAYER_ENV_ALLOW,
    AnswerCollector,
    ClaudeAgent,
    slayer_server_env,
)
from slayer_evals.core import PROFILE_SPECS, PROFILES, Profile, Submission, Toolset
from slayer_evals.dataset import BuiltDataset
from slayer_evals.tasks import PROMPT_DENY_LIST
from tests.fake_sdk import MODEL, make_input
from tests.helpers import MCP_FIXTURES, call_sdk_tool, list_sdk_tools, servers_of

TELEMETRY = (
    "DISABLE_TELEMETRY",
    "DISABLE_ERROR_REPORTING",
    "DISABLE_AUTOUPDATER",
    "DISABLE_NON_ESSENTIAL_MODEL_CALLS",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
)
CREDENTIALS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# The answer format asks for null group labels; that hints at no task's pitfall.
SYSTEM_PROMPT_ALLOWED = ("null",)
SLAYER_NOW = "SLAYER_NOW"
TOOL_SEARCH = "ENABLE_TOOL_SEARCH"
SLAYER_PROFILES: tuple[Profile, ...] = (
    "slayer",
    "slayer+python",
    "slayer-sql",
    "slayer-sql+python",
    "slayer-json",
    "slayer-json+python",
)
MOTLEY_PROFILES: tuple[Profile, ...] = ("motley", "motley+python")


def options(tmp_path: Path, profile: Profile = "slayer", now: dt.date | None = None, tool_search: bool = True):
    inp = make_input(tmp_path, profile=profile, now=now, tool_search=tool_search)
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    return inp, ClaudeAgent(model=MODEL).build_options(inp, config_dir=config_dir, collector=AnswerCollector())


def test_hermetic_options(tmp_path: Path):
    inp, opts = options(tmp_path)
    assert opts.tools == []
    assert opts.setting_sources == []
    assert opts.model == MODEL
    assert opts.max_turns == inp.env.max_turns
    assert opts.cwd is not None
    assert Path(opts.cwd) == inp.env.trial_dir
    assert opts.env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "cfg")
    for var in TELEMETRY:
        assert opts.env[var] == "1", var
    caching = [
        v
        for v in ("FORCE_PROMPT_CACHING_5M", "ENABLE_PROMPT_CACHING_1H", "DISABLE_PROMPT_CACHING")
        if opts.env.get(v) == "1"
    ]
    assert len(caching) == 1


def test_credentials_passed_to_agent_env(tmp_path: Path):
    inp, opts = options(tmp_path)
    for k, v in inp.env.credentials.items():
        assert opts.env[k] == v


def test_profile_servers(tmp_path: Path):
    _, opts = options(tmp_path)
    assert set(servers_of(opts)) == {"slayer", "bench"}
    _, with_py = options(tmp_path / "b", profile="slayer+python")
    assert set(servers_of(with_py)) == {"slayer", "bench"}


@pytest.mark.parametrize("profile", [*SLAYER_PROFILES, "sql+python", *MOTLEY_PROFILES])
def test_servers_of_every_profile(tmp_path: Path, profile: Profile):
    _, opts = options(tmp_path, profile=profile)
    data = {"slayer": {"slayer"}, "motley": {"motley"}, "sql": set()}[PROFILE_SPECS[profile].surface]
    assert set(servers_of(opts)) == {*data, "bench"}


def test_no_slayer_in_the_raw_sql_profile(tmp_path: Path):
    _, opts = options(tmp_path, profile="sql+python")
    assert set(servers_of(opts)) == {"bench"}
    assert not any(t.startswith("mcp__slayer") for t in opts.allowed_tools)


def test_slayer_server_runs_on_trial_store(tmp_path: Path):
    inp, opts = options(tmp_path)
    slayer = servers_of(opts)["slayer"]
    args = slayer["args"]
    start = args.index(inp.env.slayer_command[0])
    assert args[start : start + 2] == [inp.env.slayer_command[0], "mcp"]
    assert args[args.index("--storage") + 1] == str(inp.env.store_dir)


def test_slayer_launched_with_only_the_allow_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in CREDENTIALS:
        monkeypatch.setenv(var, "secret-" + var)
    monkeypatch.setenv("SOME_UNRELATED_SECRET", "x")
    inp, opts = options(tmp_path)
    slayer = servers_of(opts)["slayer"]
    args = slayer["args"]
    assert Path(slayer["command"]).name == "env"
    assert args[0] == "-i"
    assignments = args[1 : args.index(inp.env.slayer_command[0])]
    assert {a.split("=", 1)[0] for a in assignments} <= set(SLAYER_ENV_ALLOW)
    assert not any("secret" in a for a in args)


def test_slayer_subprocess_has_no_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in CREDENTIALS:
        monkeypatch.setenv(var, "secret-" + var)
    monkeypatch.setenv("SOME_UNRELATED_SECRET", "x")
    _, opts = options(tmp_path)
    env = servers_of(opts)["slayer"]["env"]
    for var in CREDENTIALS:
        assert var not in env
    assert "SOME_UNRELATED_SECRET" not in env
    assert "PATH" in env


def test_slayer_server_env_is_allow_list():
    env = slayer_server_env(
        {
            "PATH": "/bin",
            "HOME": "/home/u",
            "ANTHROPIC_API_KEY": "k",
            "CLAUDE_CODE_OAUTH_TOKEN": "t",
            "AWS_SECRET_ACCESS_KEY": "a",
            "OPENAI_API_KEY": "o",
        }
    )
    assert env["PATH"] == "/bin"
    for var in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY"):
        assert var not in env


@pytest.mark.parametrize(
    "profile, tools",
    [
        ("slayer", ["submit_answer"]),
        ("slayer+python", ["python", "submit_answer"]),
        ("slayer-sql", ["submit_answer"]),
        ("slayer-sql+python", ["python", "submit_answer"]),
        ("slayer-json", ["submit_answer"]),
        ("slayer-json+python", ["python", "submit_answer"]),
        ("sql+python", ["python", "sql", "submit_answer"]),
        ("motley", ["submit_answer"]),
        ("motley+python", ["python", "submit_answer"]),
    ],
)
async def test_bench_tools_of_every_profile(tmp_path: Path, profile: Profile, tools: list[str]):
    _, opts = options(tmp_path, profile=profile)
    assert await list_sdk_tools(servers_of(opts)["bench"]) == tools


@pytest.mark.parametrize(
    "profile, tail",
    [
        ("slayer", []),
        ("slayer+python", []),
        ("slayer-sql", ["--flavor", "sql"]),
        ("slayer-sql+python", ["--flavor", "sql"]),
        ("slayer-json", ["--flavor", "json"]),
        ("slayer-json+python", ["--flavor", "json"]),
    ],
)
def test_slayer_argv_per_profile(tmp_path: Path, profile: Profile, tail: list[str]):
    store = tmp_path / "store"
    expected = ["/opt/slayer/bin/slayer", "mcp", "--storage", str(store), *tail]
    assert claude_module.slayer_server_argv(["/opt/slayer/bin/slayer"], store, profile) == expected
    assert agents_module.slayer_server_argv is claude_module.slayer_server_argv


@pytest.mark.parametrize(
    "profile, tail",
    [("slayer", []), ("slayer-sql", ["--flavor", "sql"]), ("slayer-json+python", ["--flavor", "json"])],
)
def test_flavour_arguments_reach_the_server(tmp_path: Path, profile: Profile, tail: list[str]):
    inp, opts = options(tmp_path, profile=profile)
    args = servers_of(opts)["slayer"]["args"]
    assert args[-3 - len(tail) :] == ["mcp", "--storage", str(inp.env.store_dir), *tail]
    start = args.index(inp.env.slayer_command[0])
    assert args[start:] == claude_module.slayer_server_argv(inp.env.slayer_command, inp.env.store_dir, profile)


def test_slayer_server_env_pins_the_clock_only_when_asked():
    pinned = claude_module.slayer_server_env({"PATH": "/bin"}, now=dt.date(2026, 1, 15))
    assert pinned == {"PATH": "/bin", SLAYER_NOW: "2026-01-15"}
    assert slayer_server_env({"PATH": "/bin", SLAYER_NOW: "2020-01-01"}) == {"PATH": "/bin"}
    assert claude_module.SLAYER_NOW_VAR == SLAYER_NOW


def test_pinned_clock_reaches_the_slayer_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(SLAYER_NOW, "2020-01-01")
    inp, opts = options(tmp_path, now=dt.date(2026, 1, 15))
    slayer = servers_of(opts)["slayer"]
    assignments = slayer["args"][1 : slayer["args"].index(inp.env.slayer_command[0])]
    assert f"{SLAYER_NOW}=2026-01-15" in assignments
    assert f"{SLAYER_NOW}=2020-01-01" not in assignments
    assert slayer["env"][SLAYER_NOW] == "2026-01-15"


def test_host_clock_does_not_reach_an_unpinned_trial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(SLAYER_NOW, "2020-01-01")
    _, opts = options(tmp_path)
    slayer = servers_of(opts)["slayer"]
    assert SLAYER_NOW not in slayer["env"]
    assert not any(a.startswith(f"{SLAYER_NOW}=") for a in slayer["args"])


@pytest.mark.parametrize("tool_search, host, expected", [(True, "false", "true"), (False, "true", "false")])
def test_tool_search_pinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_search: bool, host: str, expected: str
):
    monkeypatch.setenv(TOOL_SEARCH, host)
    _, opts = options(tmp_path, tool_search=tool_search)
    assert opts.env[TOOL_SEARCH] == expected
    assert claude_module.TOOL_SEARCH_VAR == TOOL_SEARCH


@pytest.mark.parametrize("profile", ["sql+python", "motley"])
def test_tool_search_pinned_without_slayer(tmp_path: Path, profile: Profile):
    _, opts = options(tmp_path, profile=profile, tool_search=False)
    assert opts.env[TOOL_SEARCH] == "false"


async def test_profile_tool_sets(tmp_path: Path):
    _, plain = options(tmp_path / "a")
    _, with_py = options(tmp_path / "b", profile="slayer+python")
    _, raw = options(tmp_path / "c", profile="sql+python")
    assert await list_sdk_tools(servers_of(plain)["bench"]) == ["submit_answer"]
    assert await list_sdk_tools(servers_of(with_py)["bench"]) == ["python", "submit_answer"]
    assert await list_sdk_tools(servers_of(raw)["bench"]) == ["python", "sql", "submit_answer"]


def prompts(tmp_path: Path) -> dict[str, str]:
    return {p: str(options(tmp_path / p.replace("+", "_"), profile=p)[1].system_prompt) for p in PROFILES}


def test_system_prompt_per_profile(tmp_path: Path):
    by = prompts(tmp_path)
    assert len(by) == 9
    assert by["slayer"] == by["slayer+python"]
    assert JSON_RESULTS_SENTENCE not in by["sql+python"]
    assert 'format="json"' not in by["sql+python"]
    for profile in (*SLAYER_PROFILES, *MOTLEY_PROFILES):
        assert JSON_RESULTS_SENTENCE in by[profile], profile
        assert by[profile].replace(JSON_RESULTS_SENTENCE, "").split() == by["sql+python"].split(), profile


RULES = (
    "## jaffle-money-in-cents\nMoney is stored as integer cents.\n\n## jaffle-data-coverage\nOrders end 2026-10-29.\n"
)


def options_with_rules(tmp_path: Path, profile: Profile = "sql+python", rules: str | None = RULES):
    inp = make_input(tmp_path, profile=profile)
    inp = inp.model_copy(update={"env": inp.env.model_copy(update={"business_rules": rules})})
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    return ClaudeAgent(model=MODEL).build_options(inp, config_dir=config_dir, collector=AnswerCollector())


def test_business_rules_in_the_system_prompt(tmp_path: Path):
    plain = str(options(tmp_path / "a", profile="sql+python")[1].system_prompt)
    with_rules = str(options_with_rules(tmp_path / "b").system_prompt)
    assert with_rules.startswith(plain)
    assert with_rules.endswith(RULES)
    heading = with_rules[len(plain) : -len(RULES)]
    assert "business rules" in heading.lower()


def test_no_rules_no_heading(tmp_path: Path):
    plain = str(options(tmp_path / "a", profile="sql+python")[1].system_prompt)
    assert str(options_with_rules(tmp_path / "b", rules=None).system_prompt) == plain
    assert "business rules" not in plain.lower()


def test_system_prompt_generic(tmp_path: Path):
    for profile, prompt in prompts(tmp_path).items():
        low = prompt.lower()
        for kw in PROMPT_DENY_LIST:
            if kw not in SYSTEM_PROMPT_ALLOWED:
                assert kw.lower() not in low, (profile, kw)
        for word in ("partition", "rolling", "rank", "re-aggregat", "time shift", "Q1", "slayer", "trap"):
            assert word.lower() not in low, (profile, word)


def test_prompt_is_not_in_system_prompt(tmp_path: Path):
    inp, opts = options(tmp_path)
    assert inp.prompt not in str(opts.system_prompt)


async def test_submit_answer_accepts_valid(tmp_path: Path):
    collector = AnswerCollector()
    inp = make_input(tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    opts = ClaudeAgent(model=MODEL).build_options(inp, config_dir=cfg, collector=collector)
    bench = servers_of(opts)["bench"]
    args = {"columns": ["region", "total"], "rows": [["North", 1.5], ["South", None]], "message": "done"}
    is_error, _ = await call_sdk_tool(bench, "submit_answer", args)
    assert not is_error
    assert collector.submission == Submission(**args)


async def test_ragged_submission_rejected(tmp_path: Path):
    collector = AnswerCollector()
    inp = make_input(tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    opts = ClaudeAgent(model=MODEL).build_options(inp, config_dir=cfg, collector=collector)
    bench = servers_of(opts)["bench"]
    is_error, text = await call_sdk_tool(
        bench, "submit_answer", {"columns": ["a", "b"], "rows": [[1, 2], [3]], "message": ""}
    )
    assert is_error
    assert text
    assert collector.submission is None
    is_error, _ = await call_sdk_tool(bench, "submit_answer", {"columns": ["a", "b"], "rows": [[1, 2]], "message": ""})
    assert not is_error
    assert collector.submission is not None


async def test_first_submission_wins(tmp_path: Path):
    collector = AnswerCollector()
    inp = make_input(tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    bench = servers_of(ClaudeAgent(model=MODEL).build_options(inp, config_dir=cfg, collector=collector))["bench"]
    await call_sdk_tool(bench, "submit_answer", {"columns": ["a"], "rows": [[1]], "message": "first"})
    await call_sdk_tool(bench, "submit_answer", {"columns": ["a"], "rows": [[2]], "message": "second"})
    assert collector.submission is not None
    assert collector.submission.message == "first"


def test_every_slayer_tool_offered(tmp_path: Path):
    names = json.loads((MCP_FIXTURES / "tool_names.json").read_text())
    assert "datasets_summary" in names
    assert "models_summary" not in names
    for profile in SLAYER_PROFILES:
        _, opts = options(tmp_path / profile.replace("+", "_"), profile=profile)
        offered = {f"mcp__slayer__{n}" for n in names}
        assert not offered & set(opts.disallowed_tools)
        assert not any(t.startswith("mcp__slayer") for t in opts.disallowed_tools)
        if opts.allowed_tools:
            assert offered <= set(opts.allowed_tools) or "mcp__slayer" in opts.allowed_tools


def test_every_profile_asks_for_exact_answers(tmp_path: Path):
    for profile, prompt in prompts(tmp_path).items():
        assert EXACT_ANSWER_SENTENCE in prompt, profile
    assert "without rounding" in EXACT_ANSWER_SENTENCE
    assert "null" in EXACT_ANSWER_SENTENCE


def test_json_results_sentence_asks_for_json():
    assert 'format="json"' in JSON_RESULTS_SENTENCE


def test_system_prompt_names_the_submit_tool_exactly(tmp_path: Path):
    for profile, prompt in prompts(tmp_path).items():
        assert "mcp__bench__submit_answer" in prompt, profile


def raw_sql_bench(tmp_path: Path, built: BuiltDataset) -> tuple[Path, object]:
    inp = make_input(tmp_path, profile="sql+python")
    shutil.copy2(built.db_path, inp.env.db_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    opts = ClaudeAgent(model=MODEL).build_options(inp, config_dir=cfg, collector=AnswerCollector())
    return inp.env.db_path, servers_of(opts)["bench"]


async def test_sql_tool_runs_on_the_trial_database(tmp_path: Path, built: BuiltDataset):
    _, bench = raw_sql_bench(tmp_path, built)
    is_error, text = await call_sdk_tool(bench, "sql", {"sql": "select count(*) as n from regions"})
    assert not is_error, text
    assert json.loads(text) == {"columns": ["n"], "rows": [[5]], "truncated": False}


async def test_sql_tool_errors_are_tool_errors(tmp_path: Path, built: BuiltDataset):
    _, bench = raw_sql_bench(tmp_path, built)
    is_error, text = await call_sdk_tool(bench, "sql", {"sql": "select nope from regions"})
    assert is_error
    assert "nope" in text
    is_error, _ = await call_sdk_tool(bench, "sql", {"sql": "select 1; select 2"})
    assert is_error


async def test_raw_sql_python_is_not_given_the_database(tmp_path: Path, built: BuiltDataset):
    db_path, bench = raw_sql_bench(tmp_path, built)
    code = "import os, json; print(json.dumps({'cwd': os.getcwd(), 'files': os.listdir('.'), 'env': dict(os.environ)}))"
    is_error, text = await call_sdk_tool(bench, "python", {"code": code})
    assert not is_error, text
    seen = json.loads(text)
    assert db_path.name not in seen["files"]
    assert str(db_path) not in json.dumps(seen["env"])
    assert Path(seen["cwd"]).resolve() != db_path.parent.resolve()


# The toolset argument of the SLayer server.


def options_with_toolset(tmp_path: Path, profile: Profile, toolset: Toolset | None):
    inp = make_input(tmp_path, profile=profile, toolset=toolset)
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    return inp, ClaudeAgent(model=MODEL).build_options(inp, config_dir=config_dir, collector=AnswerCollector())


@pytest.mark.parametrize(
    "profile, toolset, tail",
    [
        ("slayer", "query", ["--toolset", "query"]),
        ("slayer+python", "all", ["--toolset", "all"]),
        ("slayer-sql", "query", ["--flavor", "sql", "--toolset", "query"]),
        ("slayer-json+python", "query", ["--flavor", "json", "--toolset", "query"]),
        ("slayer-sql", None, ["--flavor", "sql"]),
        ("slayer", None, []),
    ],
)
def test_toolset_argument_reaches_the_server(
    tmp_path: Path, profile: Profile, toolset: Toolset | None, tail: list[str]
):
    inp, opts = options_with_toolset(tmp_path, profile, toolset)
    args = servers_of(opts)["slayer"]["args"]
    start = args.index(inp.env.slayer_command[0])
    assert args[start:] == [inp.env.slayer_command[0], "mcp", "--storage", str(inp.env.store_dir), *tail]


@pytest.mark.parametrize(
    "profile, toolset, tail",
    [
        ("slayer", "query", ["--toolset", "query"]),
        ("slayer-sql", "query", ["--flavor", "sql", "--toolset", "query"]),
        ("slayer-json", "all", ["--flavor", "json", "--toolset", "all"]),
        ("slayer-sql", None, ["--flavor", "sql"]),
    ],
)
def test_slayer_argv_with_a_toolset(tmp_path: Path, profile: Profile, toolset: Toolset | None, tail: list[str]):
    store = tmp_path / "store"
    argv = claude_module.slayer_server_argv(["/opt/slayer/bin/slayer"], store, profile, toolset)
    assert argv == ["/opt/slayer/bin/slayer", "mcp", "--storage", str(store), *tail]


@pytest.mark.parametrize("profile", ["sql+python", "motley"])
def test_toolset_without_a_slayer_server(tmp_path: Path, profile: Profile):
    _, opts = options_with_toolset(tmp_path, profile, "query")
    assert "slayer" not in servers_of(opts)
    assert "--toolset" not in json.dumps({k: v for k, v in servers_of(opts).items() if k != "bench"})


def test_host_flavour_and_toolset_do_not_reach_the_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SLAYER_MCP_FLAVOR", "sql")
    monkeypatch.setenv("SLAYER_MCP_TOOLSET", "query")
    _, opts = options(tmp_path)
    slayer = servers_of(opts)["slayer"]
    for var in ("SLAYER_MCP_FLAVOR", "SLAYER_MCP_TOOLSET"):
        assert var not in slayer["env"]
        assert not any(a.startswith(f"{var}=") for a in slayer["args"])
        assert var not in SLAYER_ENV_ALLOW
    assert "--toolset" not in slayer["args"]
    assert "--flavor" not in slayer["args"]
    host = {"PATH": "/bin", "SLAYER_MCP_FLAVOR": "sql", "SLAYER_MCP_TOOLSET": "query"}
    assert slayer_server_env(host) == {"PATH": "/bin"}


def test_bench_rules_in_the_system_prompt(tmp_path: Path):
    rules = "## bench-active-customers\nAn active customer has an ok order in the last 90 days of the period.\n"
    plain = str(options(tmp_path / "a", profile="sql+python")[1].system_prompt)
    with_rules = str(options_with_rules(tmp_path / "b", rules=rules).system_prompt)
    assert with_rules.startswith(plain)
    assert with_rules.endswith(rules)
    assert "business rules" in with_rules[len(plain) : -len(rules)].lower()
