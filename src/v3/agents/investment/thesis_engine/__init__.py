from v3.agents.investment.thesis_engine.models import ThesisSnapshot

__all__ = ["ThesisEngine", "ThesisSnapshot", "ThesisStore"]


def __getattr__(name: str):
    if name == "ThesisEngine":
        from v3.agents.investment.thesis_engine.service import ThesisEngine

        return ThesisEngine
    if name == "ThesisStore":
        from v3.agents.investment.thesis_engine.store import ThesisStore

        return ThesisStore
    raise AttributeError(name)
