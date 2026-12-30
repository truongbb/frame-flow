from frameflow.ai.recap_prompts import build_script_prompt


def test_prompt_grounded():
    messages=build_script_prompt(source_language="ja", scenes=[{"start_ms":123,"end_ms":456}],transcript=["証拠"],style="neutral")
    for word in ("tiếng Việt","ngôi thứ ba","Không bịa","ja","123","456","証拠","neutral"):
        assert word in str(messages)
