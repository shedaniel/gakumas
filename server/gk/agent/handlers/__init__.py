"""Produce screen planners keyed by ScreenInfo.kind."""

from .base import ScreenHandler
from .event_choice import EventChoiceHandler

REGISTRY: dict[str, ScreenHandler] = {
    EventChoiceHandler.screen: EventChoiceHandler(),
}
