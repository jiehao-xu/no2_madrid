from pydantic import BaseModel, Field


class AssistantRequest(BaseModel):
    question: str = Field(default="Explica la predicción, sus factores principales y la orientación histórica de horarios.", min_length=3, max_length=600)


class AssistantNarrative(BaseModel):
    summary: str = Field(max_length=1800)
    outdoor_guidance: str = Field(max_length=1800)
    drivers_explanation: str = Field(max_length=1800)
    limitations: list[str] = Field(min_length=1, max_length=6)
