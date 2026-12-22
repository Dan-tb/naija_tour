"""Every structure that crosses a boundary between an agent and Python."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, BeforeValidator, Field, ValidationError, model_validator


class TripRequest(BaseModel):
    destination: str = Field(min_length=2, description="City or state in Nigeria")
    check_in: date
    check_out: date
    budget_ngn: float = Field(gt=0, description="Whole-trip budget for everyone, in naira")
    adults: int = Field(default=2, ge=1, le=20)
    rooms: int = Field(default=1, ge=1, le=10)
    interests: list[str] = Field(default_factory=list)
    area: str | None = Field(default=None, description="Preferred neighbourhood, e.g. Lekki")
    usd_rate: float | None = Field(default=None, gt=0, description="Naira per US dollar")
    origin: str | None = Field(default=None, description="Where the travellers start from")
    round_trip: bool = True
    travel_mode: Literal["cheapest", "flight", "bus"] = "cheapest"
    # Filled in once fares are known, so that the hotel limit reflects what is really left.
    travel_cost: float = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check(self) -> "TripRequest":
        if self.check_out <= self.check_in:
            raise ValueError("check-out must be after check-in")
        if (self.check_out - self.check_in).days > 30:
            raise ValueError("trips are limited to 30 nights")
        if self.rooms > self.adults:
            raise ValueError("there are more rooms than adults")
        return self

    @property
    def nights(self) -> int:
        return (self.check_out - self.check_in).days

    @property
    def days(self) -> int:
        return self.nights + 1

    @property
    def local_budget(self) -> float:
        """What is left after travel. Kept above zero so the search can still run."""
        return max(self.budget_ngn - self.travel_cost, self.budget_ngn * 0.1)


def _choice(*allowed: str, default: str | None = None) -> BeforeValidator:
    """Accept 'Beach' for 'beach', and fall back instead of failing on anything else.

    Some model providers receive the allowed values only as a hint, not as a rule.
    """

    def tidy(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        cleaned = value.strip().lower().replace(" ", "_")
        return next((a for a in allowed if a.lower() == cleaned), default)

    return BeforeValidator(tidy)


def _keep_valid(model: type[BaseModel]) -> BeforeValidator:
    """Skip malformed entries, so that one of them does not lose the whole list."""

    def sift(value: Any) -> Any:
        if not isinstance(value, list):
            return value
        good = []
        for entry in value:
            try:
                good.append(model.model_validate(entry))
            except ValidationError:
                continue
        return good

    return BeforeValidator(sift)


class PriceBasis(str, Enum):
    PER_ROOM_NIGHT = "per_room_night"
    TOTAL_STAY = "total_stay"  # all rooms, all nights
    PER_PERSON = "per_person"
    TOTAL_PARTY = "total_party"  # everyone travelling
    FREE = "free"


Currency = Literal["NGN", "USD", "EUR", "GBP"]
Category = Literal["beach", "nature", "culture", "nightlife", "lounge", "family", "other"]
TimeOfDay = Literal["morning", "afternoon", "evening"]


class Finding(BaseModel):
    """One thing an agent says it read on a page."""

    name: str = Field(description="Name exactly as written on the page")
    area: str | None = Field(default=None, description="Neighbourhood or address")
    description: str = Field(default="", description="One short sentence, in your own words")
    source_url: str = Field(description="URL of the page you OPENED and read this on")
    link: str | None = Field(default=None, description="The item's own page, if you saw one")
    price: float | None = Field(
        default=None, description="Number as shown, without currency or commas. Null if not shown"
    )
    currency: Annotated[Currency | None, _choice(*get_args(Currency))] = None
    price_basis: Annotated[PriceBasis | None, _choice(*(b.value for b in PriceBasis))] = None


class Hotel(Finding):
    rating: float | None = Field(default=None, description="Guest score out of 10")


class Restaurant(Finding):
    cuisine: str | None = None


class Sight(Finding):
    category: Annotated[Category, _choice(*get_args(Category), default="other")] = "other"


class Event(Finding):
    start_date: date
    end_date: date | None = None
    venue: str | None = None


Mode = Literal["flight", "bus"]
Direction = Literal["outbound", "return", "round_trip"]


class Fare(Finding):
    """A flight or bus fare. `name` is the airline or bus company."""

    mode: Annotated[Mode, _choice(*get_args(Mode), default="flight")] = "flight"
    direction: Annotated[Direction, _choice(*get_args(Direction))] = Field(
        description="outbound, return, or round_trip when one price covers both ways"
    )
    fare_date: date | None = Field(
        default=None,
        description="Departure date this price is for. Null for a general 'from' price",
    )
    times: str | None = Field(default=None, description="Departure times, if shown")


class HotelList(BaseModel):
    items: Annotated[list[Hotel], _keep_valid(Hotel)] = Field(default_factory=list)


class RestaurantList(BaseModel):
    items: Annotated[list[Restaurant], _keep_valid(Restaurant)] = Field(default_factory=list)


class SightList(BaseModel):
    items: Annotated[list[Sight], _keep_valid(Sight)] = Field(default_factory=list)


class EventList(BaseModel):
    items: Annotated[list[Event], _keep_valid(Event)] = Field(default_factory=list)


class FareList(BaseModel):
    items: Annotated[list[Fare], _keep_valid(Fare)] = Field(default_factory=list)


class PlanStop(BaseModel):
    time_of_day: Annotated[TimeOfDay, _choice(*get_args(TimeOfDay), default="afternoon")]
    item_id: str = Field(description="An id from the supplied list, such as R2 or S1")
    note: str = Field(default="", description="Why it fits here. No prices or opening hours")


class PlanDay(BaseModel):
    day: date
    stops: Annotated[list[PlanStop], _keep_valid(PlanStop)] = Field(default_factory=list)


class Itinerary(BaseModel):
    summary: str = ""
    days: Annotated[list[PlanDay], _keep_valid(PlanDay)] = Field(default_factory=list)
