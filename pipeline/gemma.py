"""Gemma 4 31B, the LLM of stages 0 and 1: google/gemma-4-31b-it at a fixed revision, run locally with vLLM (FP8
quantisation), temperature 0, its output constrained to JSON (vLLM structured outputs)."""

MODEL, REVISION = "google/gemma-4-31b-it", "3548789868c5356dbf307c98e6f609007b82b3eb"
LLM = None


def chat(system, texts, schema=None, max_tokens=4096):
    """One answer per user text, as (output text, finish reason): JSON that follows the schema, or any JSON object."""
    global LLM
    from vllm import LLM as VLLM
    from vllm import SamplingParams
    from vllm.sampling_params import StructuredOutputsParams

    if LLM is None:
        LLM = VLLM(model=MODEL, revision=REVISION, quantization="fp8", max_model_len=32768, gpu_memory_utilization=0.9)
    json = StructuredOutputsParams(json=schema) if schema else StructuredOutputsParams(json_object=True)
    sampling = SamplingParams(temperature=0.0, max_tokens=max_tokens, structured_outputs=json)
    outputs = LLM.chat(
        [[{"role": "system", "content": system}, {"role": "user", "content": t}] for t in texts], sampling
    )
    return [(o.outputs[0].text.strip(), o.outputs[0].finish_reason) for o in outputs]
