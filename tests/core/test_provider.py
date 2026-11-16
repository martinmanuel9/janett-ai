import pytest

from janett_ai.core.provider import ChatTurn, FakeChatProvider, ProviderError, ToolCall


def test_fake_chat_provider_runs_out():
    turn = ChatTurn(text="hi", thinking="", tool_calls=[ToolCall("c1", "t", {})])
    fake = FakeChatProvider([turn, ProviderError(message="boom")])
    messages = [{"role": "user", "content": "q"}]
    assert fake.chat("sys", messages, [], think=True) is turn
    messages.append({"role": "user", "content": "later"})
    assert fake.calls == [("sys", [{"role": "user", "content": "q"}], [], True)]
    with pytest.raises(ProviderError, match="boom"):
        fake.chat("sys", [], [], think=False)
    with pytest.raises(ProviderError, match="no turns left"):
        fake.chat("sys", [], [], think=False)
