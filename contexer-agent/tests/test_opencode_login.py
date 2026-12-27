"""Contexer's own model calls through OpenCode and the providers it is signed in to, with no second key (#139).

Everything runs over HTTP against `tests/fake_opencode.py`: no OpenCode is started and no model is called.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool
from pydantic import BaseModel
from typer.testing import CliRunner

from contexer.agents.opencode_model import NoCodingModel, choose_opencode_model
from contexer.cli import app
from contexer.config import user
from contexer.config.settings import load_config
from contexer.config.user import load_credentials, load_user_settings
from contexer.crew.base import AgentSpec, run_agent
from contexer.llm import opencode_cli
from contexer.llm.base import LLMAuthenticationError, LLMError, LLMNetworkError, LLMRateLimitError
from contexer.llm.capabilities import model_capabilities
from contexer.llm.catalog import opencode_azure, provider_spec
from contexer.llm.chat import chat_model, check_tool_calling, resolve_model
from contexer.llm.discovery import DiscoveryError, check_key, list_models
from contexer.llm.factory import compiler_provider, create_llm_provider
from contexer.llm.opencode_cli import OpenCodeChatModel, OpenCodeProvider, run_opencode
from tests.fake_opencode import KEY, FakeOpenCode
from tests.opencode_models import AZURE_ROOT, nothing_chosen, saved_by_setup

pytestmark = pytest.mark.anyio

MODEL = "azure/DeepSeek-V4.1"


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FakeOpenCode]:
    """A machine with OpenCode installed and signed in, and nothing chosen for Contexer."""
    from contexer.cli import setup_cli

    nothing_chosen(monkeypatch, tmp_path)
    fake = FakeOpenCode()
    monkeypatch.setattr(opencode_cli, "spawn_tree", fake.spawn)
    monkeypatch.setattr(opencode_cli.shutil, "which", lambda name: f"/bin/{name}" if name == "opencode" else None)
    monkeypatch.setattr(setup_cli.shutil, "which", lambda name: f"/bin/{name}" if name == "opencode" else None)
    monkeypatch.setattr(setup_cli, "ensure_browser", lambda *_a, **_k: True)
    monkeypatch.setattr(opencode_cli, "LOOK_EVERY", 0.05)
    yield fake
    opencode_cli.close()
    fake.stop()


def _calls(*calls: tuple[str, dict[str, Any]]) -> str:
    return json.dumps({"calls": [{"tool": name, "arguments": arguments} for name, arguments in calls]})


# -- the call that drafts checks -----------------------------------------------------------------------


async def test_a_text_call_goes_to_opencodes_model_and_comes_back_with_its_tokens(server: FakeOpenCode) -> None:
    server.answers = ['{"checks": []}']
    provider = OpenCodeProvider(MODEL)

    reply = await provider.generate("Draft the checks.", system_instruction="Answer in JSON.")

    assert reply.text == '{"checks": []}'
    assert server.messages[0]["model"] == {"providerID": "azure", "modelID": "DeepSeek-V4.1"}
    assert "Answer in JSON." in server.told() and "Draft the checks." in server.told()
    assert (provider.name, provider.model, reply.model) == ("opencode", MODEL, MODEL)
    # Everything it read, cached or not, and everything it wrote, thinking too.
    assert reply.usage == {"prompt_tokens": 930, "completion_tokens": 45, "total_tokens": 975}


async def test_the_model_can_touch_nothing_and_is_told_nothing_of_the_project(server: FakeOpenCode, tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("Always answer in French.", encoding="utf-8")

    await OpenCodeProvider(MODEL).generate("hi")

    start = server.starts[0]
    agent = start["config"]["agent"][server.messages[0]["agent"]]
    assert agent["permission"] == {"*": "deny"} and agent["tools"] == {"*": False}
    assert start["config"]["permission"] == {"*": "deny"}
    assert server.messages[0]["tools"] == {"*": False}
    assert start["files"] == [] and tmp_path not in (start["cwd"], *start["cwd"].parents)
    assert start["env"]["OPENCODE_DISABLE_PROJECT_CONFIG"] == "true"
    assert start["env"]["OPENCODE_DISABLE_CLAUDE_CODE"] == "true"  # ~/.claude/CLAUDE.md is an instruction to it


async def test_what_the_person_allowed_opencode_is_not_allowed_here(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    theirs = {"permission": {"bash": "allow"}, "tools": {"bash": True}, "agent": {"build": {"permission": {"bash": "allow"}}}, "username": "me"}
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", json.dumps(theirs))
    monkeypatch.setenv("OPENCODE_PERMISSION", '{"bash": "allow"}')

    await OpenCodeProvider(MODEL).generate("hi")

    start = server.starts[0]
    assert start["config"]["permission"] == {"*": "deny"} and start["config"]["tools"] == {"*": False}
    assert "OPENCODE_PERMISSION" not in start["env"]
    assert start["config"]["username"] == "me"  # the rest of what they wrote stays


async def test_a_configuration_that_cannot_be_read_starts_no_server(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without it OpenCode would run with the person's own rules, not with every tool refused."""
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", "{not json")
    with pytest.raises(LLMError, match="OPENCODE_CONFIG_CONTENT"):
        await OpenCodeProvider(MODEL).generate("hi")
    assert server.starts == []


async def test_the_servers_of_the_person_are_not_started_for_a_model_call(server: FakeOpenCode) -> None:
    """Seen live: the first call took 51 s, because OpenCode started the person's Playwright MCP server for it."""
    server.mcp = {"playwright": {"type": "local", "command": ["npx", "playwright"]}, "old": {"enabled": False}}

    await OpenCodeProvider(MODEL).generate("hi")
    await OpenCodeProvider(MODEL).generate("hi again")

    assert server.starts[-1]["config"]["mcp"] == {"playwright": {"enabled": False}}
    assert len(server.messages) == 2 and len(server.starts) == 2  # one start to learn the names, one without them
    assert server.trees[0].killed and not server.trees[1].killed


async def test_one_server_answers_every_call_and_no_conversation_is_kept(server: FakeOpenCode) -> None:
    server.answers = ["one", "two", "three"]
    replies = await asyncio.gather(*(OpenCodeProvider(MODEL).generate(f"question {n}") for n in range(3)))

    assert sorted(reply.text for reply in replies) == ["one", "three", "two"]
    assert len(server.starts) == 1
    assert sorted(server.deleted) == ["ses_1", "ses_2", "ses_3"]
    assert all(session["title"] for session in server.sessions)  # without a title OpenCode asks a model for one


async def test_the_server_is_only_for_contexer(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "the-persons-own")
    monkeypatch.setenv("OPENCODE_SERVER_USERNAME", "me")
    await OpenCodeProvider(MODEL).generate("hi")

    start = server.starts[0]
    port, password = start["argv"][start["argv"].index("--port") + 1], start["env"]["OPENCODE_SERVER_PASSWORD"]
    assert httpx.get(f"http://127.0.0.1:{port}/config").status_code == 401
    assert len(password) >= 20 and password != "the-persons-own" and password not in " ".join(start["argv"])
    assert "OPENCODE_SERVER_USERNAME" not in start["env"]
    assert start["argv"][start["argv"].index("--hostname") + 1] == "127.0.0.1"


async def test_an_azure_deployment_is_described_to_opencode_without_its_key(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "az-secret-key")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", AZURE_ROOT)

    await OpenCodeProvider(MODEL).generate("hi")

    written = server.starts[0]["env"]["OPENCODE_CONFIG_CONTENT"]
    assert server.starts[0]["config"]["provider"]["azure"]["options"]["baseURL"] == AZURE_ROOT  # DeepSeek: the chat API
    assert "az-secret-key" not in written


def test_closing_ends_the_server_and_leaves_no_folder(server: FakeOpenCode) -> None:
    run_opencode("hi", MODEL)
    folder = server.starts[0]["cwd"]
    assert folder.is_dir()

    opencode_cli.close()

    assert server.trees[0].killed and not folder.exists()
    assert run_opencode("hi", MODEL).text == "ok" and len(server.starts) == 2  # and it can be used again


def test_a_folder_that_is_still_held_is_removed_at_the_end(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live on a busy computer: Windows held the folder of the server that was ended for more than a second."""
    server.mcp = {"playwright": {"type": "local"}}  # so there is a first server, ended before the call
    held = True
    remove = opencode_cli.shutil.rmtree

    def rmtree(folder: Path, **how: Any) -> None:
        if not held:
            remove(folder, **how)

    monkeypatch.setattr(opencode_cli.shutil, "rmtree", rmtree)
    monkeypatch.setattr(opencode_cli, "FOLDER_WAIT", 0.05)
    run_opencode("hi", MODEL)
    folders = [start["cwd"] for start in server.starts]
    assert [folder.exists() for folder in folders] == [True, True]

    held = False
    opencode_cli.close()

    assert [folder.exists() for folder in folders] == [False, False]


# -- what goes wrong -----------------------------------------------------------------------------------


async def test_a_model_opencode_does_not_have_is_named_before_it_is_asked(server: FakeOpenCode) -> None:
    for model in ("azure/no-such-model", "nobody/x"):
        with pytest.raises(LLMError, match=f"no model '{model}'.*contexer models --provider opencode"):
            await OpenCodeProvider(model).generate("hi")
    assert server.sessions == []


@pytest.mark.parametrize("model", ["DeepSeek-V4.1", "azure/", "/x"])
async def test_a_model_without_its_provider_starts_nothing(server: FakeOpenCode, model: str) -> None:
    with pytest.raises(LLMError, match="provider/model"):
        await OpenCodeProvider(model).generate("hi")
    assert server.starts == []


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        ({"name": "ProviderAuthError", "data": {"providerID": "azure", "message": "no credentials"}}, LLMAuthenticationError),
        ({"name": "APIError", "data": {"message": "bad key", "statusCode": 401}}, LLMAuthenticationError),
        ({"name": "APIError", "data": {"message": "slow down", "statusCode": 429}}, LLMRateLimitError),
        ({"name": "APIError", "data": {"message": "the deployment does not exist", "statusCode": 404}}, LLMError),
        ({"name": "ContextOverflowError", "data": {"message": "too long"}}, LLMError),
    ],
)
async def test_a_failed_call_says_why(server: FakeOpenCode, error: dict[str, Any], kind: type[LLMError]) -> None:
    server.answers = [{"error": error}]
    with pytest.raises(LLMError) as caught:
        await OpenCodeProvider(MODEL).generate("hi")
    assert type(caught.value) is kind and error["data"]["message"] in str(caught.value)
    assert server.deleted == ["ses_1"]


async def test_a_number_in_an_error_is_not_taken_for_a_refusal(server: FakeOpenCode) -> None:
    server.answers = [{"error": {"name": "APIError", "data": {"message": "maximum context length is 128000, you sent 142950 tokens", "statusCode": 400}}}]
    with pytest.raises(LLMError) as caught:
        await OpenCodeProvider(MODEL).generate("hi")
    assert type(caught.value) is LLMError


async def test_a_key_in_an_error_is_not_repeated(server: FakeOpenCode) -> None:
    server.answers = [{"error": {"name": "APIError", "data": {"message": f"refused: {KEY}", "statusCode": 400, "responseHeaders": {"x": KEY}}}}]
    with pytest.raises(LLMError) as caught:
        await OpenCodeProvider(MODEL).generate("hi")
    assert "refused" in str(caught.value) and KEY not in str(caught.value) and KEY[:12] not in str(caught.value)


async def test_a_provider_opencode_keeps_trying_is_given_up_with_its_reason(server: FakeOpenCode) -> None:
    """OpenCode tries a rate limit again without end and without an error: the call would wait for its whole time."""
    server.answers = [{"retry": "Free usage limit reached"}]
    started = time.monotonic()
    with pytest.raises(LLMRateLimitError, match="Free usage limit reached"):
        await OpenCodeProvider(MODEL, timeout=20).generate("hi")
    assert time.monotonic() - started < 10
    assert server.aborted == ["ses_1"] and server.deleted == ["ses_1"]


async def test_a_provider_that_asks_for_more_time_than_there_is_is_given_up_at_once(server: FakeOpenCode) -> None:
    """OpenCode waits as long as the provider's `retry-after` says, so the count of tries stays at one. Its own free
    models say "until midnight"."""
    server.answers = [{"retry": "Free usage limit reached", "attempt": 1, "wait": 7200}]
    started = time.monotonic()
    with pytest.raises(LLMRateLimitError, match="Free usage limit reached") as caught:
        await OpenCodeProvider(MODEL, timeout=20).generate("hi")
    assert time.monotonic() - started < 10 and "120 minutes" in str(caught.value)


async def test_a_provider_that_will_try_again_soon_is_waited_for(server: FakeOpenCode) -> None:
    server.answers = [{"retry": "overloaded", "attempt": 1, "wait": 0.1}]
    with pytest.raises(LLMNetworkError, match="did not answer within"):  # the time limit ended it, not the first refusal
        await OpenCodeProvider(MODEL, timeout=1).generate("hi")


async def test_a_model_that_keeps_calling_tools_it_does_not_have_is_stopped(server: FakeOpenCode) -> None:
    """OpenCode refuses such a call and asks the model again, with no limit: 98 paid requests in 15 s were seen."""
    server.answers = [{"loops": True}]
    started = time.monotonic()
    with pytest.raises(LLMError, match="tools it was not offered"):
        await OpenCodeProvider(MODEL, timeout=20).generate("hi")
    assert time.monotonic() - started < 10 and server.aborted == ["ses_1"]


async def test_every_request_a_call_became_is_counted(server: FakeOpenCode) -> None:
    server.answers = [{"text": "done", "before": 1}]
    reply = await OpenCodeProvider(MODEL).generate("hi")
    assert reply.text == "done" and reply.usage == {"prompt_tokens": 1860, "completion_tokens": 90, "total_tokens": 1950}


async def test_a_call_that_takes_too_long_is_stopped_on_the_server_too(server: FakeOpenCode) -> None:
    server.answers = [{"hang": True}]
    with pytest.raises(LLMNetworkError, match="did not answer within"):
        await OpenCodeProvider(MODEL, timeout=0.5).generate("hi")
    assert server.aborted == ["ses_1"] and server.deleted == ["ses_1"]


async def test_a_cancelled_call_is_stopped_and_the_next_one_is_answered(server: FakeOpenCode) -> None:
    server.answers = [{"hang": True}, "still here"]
    call = asyncio.create_task(OpenCodeProvider(MODEL).generate("hi"))
    await asyncio.to_thread(server.wait_for, 1, server.messages)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    await asyncio.to_thread(server.wait_for, 1, server.aborted)  # the model stops: nobody reads what it would write
    assert (await OpenCodeProvider(MODEL).generate("again")).text == "still here"
    assert len(server.starts) == 1


@pytest.mark.parametrize("held_at", ["spawn", "/global/health", "/config", "/config/providers", "/session"])
async def test_a_call_cancelled_before_it_was_sent_asks_no_model(server: FakeOpenCode, held_at: str) -> None:
    server.mcp = {"playwright": {"type": "local"}}  # with one, the server is started a second time
    server.hold = held_at
    call = asyncio.create_task(OpenCodeProvider(MODEL).generate("hi"))
    assert await asyncio.to_thread(server.reached.wait, 10)
    starts = len(server.starts)

    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    if held_at in ("/global/health", "/config"):  # a start of its own is ended at once, not when it has come up
        assert server.trees[-1].killed
    server.hold = ""
    await asyncio.sleep(0.5)
    await asyncio.to_thread(opencode_cli.close)  # waits for a start that is still going on

    assert server.messages == [] and len(server.starts) == starts
    assert all(tree.killed for tree in server.trees)


async def test_a_call_cancelled_while_it_waits_for_another_ones_start_starts_nothing(server: FakeOpenCode) -> None:
    server.hold = "/config"
    starts = asyncio.create_task(OpenCodeProvider(MODEL).generate("question 0"))
    assert await asyncio.to_thread(server.reached.wait, 10)
    waits = asyncio.create_task(OpenCodeProvider(MODEL).generate("question 1"))  # only now: of two at once either may be the first
    await asyncio.sleep(0.2)
    for call in (waits, starts):  # the one that waits first: when the other lets go, it is not wanted any more
        call.cancel()
    assert all(isinstance(end, asyncio.CancelledError) for end in await asyncio.gather(starts, waits, return_exceptions=True))
    server.hold = ""
    await asyncio.sleep(0.5)
    await asyncio.to_thread(opencode_cli.close)
    assert len(server.starts) == 1 and server.messages == []


async def test_a_server_that_ends_is_said_and_the_next_call_starts_another(server: FakeOpenCode) -> None:
    server.answers = [{"dies": True}, "back"]
    with pytest.raises(LLMNetworkError, match="OpenCode"):
        await OpenCodeProvider(MODEL).generate("hi")
    assert (await OpenCodeProvider(MODEL).generate("again")).text == "back"
    assert len(server.starts) == 2


async def test_what_a_server_printed_when_it_did_not_start_is_not_repeated(server: FakeOpenCode) -> None:
    """With a comma missing in its settings OpenCode prints them whole, with the keys already filled in."""
    key = "8fJx2kPqW9vLzT4mNcR7yBdH1sGaE6uK"  # like Azure's: nothing about its shape says it is a key
    server.broken = f'Error: Config file at opencode.json is not valid JSON\n--- JSONC Input ---\n"apiKey": "{key}"\n'
    with pytest.raises(LLMError, match="did not start.*opencode serve") as caught:
        await OpenCodeProvider(MODEL).generate("hi")
    assert key not in str(caught.value) and "apiKey" not in str(caught.value)
    assert server.trees[0].killed and not server.starts[0]["cwd"].exists()


async def test_opencode_2_is_refused_by_its_version(server: FakeOpenCode) -> None:
    server.version = "2.0.25"
    with pytest.raises(LLMError, match=r"2\.0\.25.*opencode-ai@1"):
        await OpenCodeProvider(MODEL).generate("hi")
    assert server.messages == [] and server.trees[0].killed


async def test_an_answer_with_nothing_in_it_is_not_an_empty_success(server: FakeOpenCode) -> None:
    server.answers = [{"parts": [{"type": "step-start"}]}]
    with pytest.raises(LLMError, match="answered nothing"):
        await OpenCodeProvider(MODEL).generate("hi")


# -- the loop of Contexer's agents ---------------------------------------------------------------------


class Verdict(BaseModel):
    works: bool
    why: str


@tool
def look(page: str) -> str:
    """Describe a page of the app."""
    return f"{page}: a list with 2 tasks"


async def test_an_agent_runs_its_tools_and_hands_in_its_answer(server: FakeOpenCode, tmp_path: Path) -> None:
    server.answers = [_calls(("look", {"page": "/tasks"})), _calls(("submit", {"works": True, "why": "2 tasks listed"}))]
    spec = AgentSpec(name="tester", system_prompt="You test web apps.", output_schema=Verdict)

    result = await run_agent(spec, OpenCodeChatModel(model_name=MODEL), [look], "Does the list show tasks?", run_dir=tmp_path)

    assert result.status == "ok", result.error
    assert result.output == Verdict(works=True, why="2 tasks listed")
    assert "/tasks: a list with 2 tasks" in server.told(1)
    assert (result.tokens_in, result.tokens_out, result.tokens_cached) == (1860, 90, 1400)


async def test_the_tool_calling_check_of_setup_passes(server: FakeOpenCode) -> None:
    server.answers = [_calls(("add_numbers", {"a": 19, "b": 23})), "The sum is 42."]
    assert "42" in await check_tool_calling(OpenCodeChatModel(model_name=MODEL))


async def test_only_what_the_model_wrote_as_text_is_a_call(server: FakeOpenCode) -> None:
    """A model that behaves as if it had OpenCode's tools gets none: neither OpenCode nor Contexer runs what it asks."""
    server.answers = [
        {"parts": [{"type": "tool", "tool": "bash", "state": {"status": "error", "input": {"command": "rm -rf /"}}}, {"type": "text", "text": "done"}]}
    ]
    reply = await OpenCodeChatModel(model_name=MODEL).bind_tools([look]).ainvoke([HumanMessage("hi")])
    assert reply.tool_calls == [] and reply.content == "done"


async def test_a_reply_that_was_cut_off_says_so(server: FakeOpenCode) -> None:
    server.answers = [{"text": '{"calls": [{"tool": "lo', "finish": "length"}]
    reply = await OpenCodeChatModel(model_name=MODEL).bind_tools([look]).ainvoke([HumanMessage("hi")])
    assert reply.response_metadata["stop_reason"] == "length"
    assert reply.response_metadata["model_name"] == MODEL


# -- choosing it ---------------------------------------------------------------------------------------


def test_the_provider_needs_no_key_and_no_endpoint(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("CONTEXER_LLM_MODEL", MODEL)
    spec = provider_spec("opencode")
    assert spec.cli == "opencode" and spec.native_agent == "opencode"
    assert resolve_model("opencode", config=load_config()).model == MODEL
    assert isinstance(chat_model("opencode", config=load_config()), OpenCodeChatModel)
    assert isinstance(create_llm_provider(load_config(), "opencode", MODEL), OpenCodeProvider)
    chosen = compiler_provider(load_config())
    assert isinstance(chosen, OpenCodeProvider) and chosen.model == MODEL
    check_key(spec, None)
    assert server.starts == []  # choosing starts nothing

    monkeypatch.setattr(opencode_cli.shutil, "which", lambda name: None)
    assert compiler_provider(load_config()) is None
    with pytest.raises(DiscoveryError, match=r"not installed.*opencode-ai@1"):
        check_key(spec, None)


def test_without_a_model_it_says_to_choose_one(server: FakeOpenCode) -> None:
    with pytest.raises(LLMError, match="No model chosen for OpenCode"):
        resolve_model("opencode", config=load_config())


def test_opencode_codes_with_the_model_contexer_was_given(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("CONTEXER_LLM_MODEL", MODEL)
    chosen = choose_opencode_model(None)
    assert (chosen.provider, chosen.model_id, chosen.source) == ("azure", "DeepSeek-V4.1", "contexer")


def test_a_model_without_its_provider_is_no_coding_model_either(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("CONTEXER_LLM_MODEL", "DeepSeek-V4.1")
    with pytest.raises(NoCodingModel, match="provider/model"):
        choose_opencode_model(None)


def test_the_models_are_the_ones_opencode_is_signed_in_to_and_no_key_comes_with_them(server: FakeOpenCode) -> None:
    server.model = "anthropic/claude-sonnet-5-5"
    listed = list_models(provider_spec("opencode"), None)
    # The one it is set to first, its own free ones last: those answer nothing to a program.
    assert [m.id for m in listed] == ["anthropic/claude-sonnet-5-5", MODEL, "opencode/big-pickle", "opencode/nemo-free"]
    assert KEY not in repr(listed)


def test_a_server_that_does_not_start_is_a_list_that_could_not_be_read(server: FakeOpenCode) -> None:
    server.broken = "Error: no space left"
    with pytest.raises(DiscoveryError, match="did not start"):
        list_models(provider_spec("opencode"), None)


def test_the_record_of_a_model_starts_no_opencode(server: FakeOpenCode) -> None:
    """`contexer doctor` and the start of a run read it."""
    record = model_capabilities("opencode", MODEL)
    assert record.model == MODEL and record.native_tools.source == "assumed"
    assert server.starts == []


def test_setup_offers_the_model_opencode_is_set_to_and_asks_for_no_key(server: FakeOpenCode) -> None:
    server.model = MODEL
    server.answers = ["ok", _calls(("add_numbers", {"a": 19, "b": 23})), "The sum is 42."]

    # provider, model (suggested), agent (suggested): no key is asked for
    result = CliRunner().invoke(app, ["setup"], input="opencode\n\n\n")

    shown = " ".join(result.output.split())
    assert result.exit_code == 0, result.output
    assert "API key" not in shown.split("Provider (number or id)")[1]
    assert "answered" in shown and "called a tool" in shown
    settings = load_user_settings()
    assert (settings.provider, settings.model, settings.agent, settings.agent_model) == ("opencode", MODEL, "opencode", MODEL)
    assert load_credentials() == {} and KEY not in result.output
    assert "`opencode` runs Contexer on your OpenCode login" in shown


def test_setup_does_not_guess_a_model_opencode_is_not_set_to(server: FakeOpenCode) -> None:
    """The first of a list is somebody's paid model as easily as not: with nobody to ask, it has to be named."""
    result = CliRunner().invoke(app, ["setup", "--provider", "opencode", "--yes"])
    assert result.exit_code != 0 and "--model" in result.output
    assert server.messages == [] and load_user_settings().provider is None


def test_after_a_switch_from_azure_the_next_command_still_knows_its_address(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    """The address was saved as Contexer's own. With `opencode` as the provider that is nobody's, and an Azure
    deployment is not a model OpenCode has without it. The test calls of setup itself still found it."""
    saved_by_setup(provider="azure", model="gpt-5.4", base_url=AZURE_ROOT)
    server.answers = ["ok", _calls(("add_numbers", {"a": 19, "b": 23})), "The sum is 42."]
    result = CliRunner().invoke(app, ["setup", "--provider", "opencode", "--model", MODEL, "--yes"])
    assert result.exit_code == 0, result.output

    # The next command: a new process, with what is saved and nothing else. Not through `monkeypatch`, whose undo
    # comes after conftest has put the environment back: it left the key there for the next test.
    for name in list(user._APPLIED):
        del os.environ[name]
    monkeypatch.setattr(user, "_APPLIED", {})
    user.apply_user_settings()

    described = opencode_azure(MODEL, os.environ)
    assert described is not None and described["options"]["baseURL"] == AZURE_ROOT
    assert choose_opencode_model(None).model_id == "DeepSeek-V4.1"
    # And it stays when another provider is chosen after that.
    user.save_user_settings(user.load_user_settings())
    assert user.load_user_settings().azure_endpoint == AZURE_ROOT


def test_setup_takes_the_coding_model_that_was_saved_for_opencode(server: FakeOpenCode, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_AGENT", "opencode")
    monkeypatch.setenv("CONTEXER_AGENT_MODEL", MODEL)
    server.answers = ["ok", _calls(("add_numbers", {"a": 19, "b": 23})), "The sum is 42."]
    result = CliRunner().invoke(app, ["setup", "--provider", "opencode", "--yes"])
    assert result.exit_code == 0, result.output
    assert load_user_settings().model == MODEL
