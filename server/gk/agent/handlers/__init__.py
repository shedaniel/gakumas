"""Produce screen planners keyed by ScreenInfo.kind."""

from .base import ScreenHandler
from .event_choice import EventChoiceHandler
from .week_schedule import WeekScheduleHandler
from .popup_reward import PopupRewardHandler

REGISTRY: dict[str, ScreenHandler] = {
    EventChoiceHandler.screen: EventChoiceHandler(),
    WeekScheduleHandler.screen: WeekScheduleHandler(),
    PopupRewardHandler.screen: PopupRewardHandler(),
}
