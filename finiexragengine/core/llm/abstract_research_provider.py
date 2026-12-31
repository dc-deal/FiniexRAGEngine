"""Abstract base for a research provider: a model that searches the web before it answers."""
from abc import ABC, abstractmethod

from finiexragengine.types.llm_types import ResearchAnswer


class AbstractResearchProvider(ABC):
    """Web research behind one call: the model runs its own searches and answers in prose, citing the sources it
    used. Kept apart from `AbstractLLMProvider` (structured output over the data we hand in): a researched answer
    brings facts from outside the engine, so a caller treats it as a different kind of text."""

    @abstractmethod
    def research(self, prompt: str) -> ResearchAnswer:
        """Run one researched answer for `prompt`: its text, the citations, the searches it ran and what it cost."""
        ...
