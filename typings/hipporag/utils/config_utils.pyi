"""Consumed configuration fields from HippoRAG 2.0.0a5."""

class BaseConfig:
    llm_name: str
    save_openie: bool
    embedding_model_name: str
    linking_top_k: int
    save_dir: str
    llm_supports_max_completion_tokens: bool | None

    def __init__(
        self,
        *,
        llm_name: str = ...,
        save_openie: bool = ...,
        embedding_model_name: str = ...,
        linking_top_k: int = ...,
        save_dir: str = ...,
        llm_supports_max_completion_tokens: bool | None = None,
    ) -> None: ...
