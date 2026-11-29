from __future__ import annotations

import numpy as np
from faker import Faker
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .base import Generator, weighted_choice


class AgeGroup(BaseModel):
    """A weighted age band used for calibrated age sampling."""

    label: str
    min: int
    max: int
    weight: float = Field(gt=0)

    @field_validator("max")
    @classmethod
    def _max_ge_min(cls, v: int, info) -> int:
        lo = info.data.get("min")
        if lo is not None and v < lo:
            raise ValueError("max must be >= min")
        return v


class PersonConfig(BaseModel):
    """Config for synthetic identity/demographic generation.

    Distributions are expected to be calibrated from reference data (e.g. ACS);
    no defaults are provided so every run makes its assumptions explicit.
    """

    model_config = ConfigDict(extra="forbid")

    locale: str = "en_US"
    sex: dict[str, float]
    race: dict[str, float]
    age_groups: list[AgeGroup]


class PersonGenerator(Generator):
    """Generates synthetic identity, demographics, and contact.

    Numeric sampling (sex/race/age) uses the shared RNG stream. Text attributes
    (names, phones, email domains) are drawn from fixed pools built once from a
    seeded Faker, then indexed with NumPy — so they are reproducible,
    checkpointable, and independent of per-person Faker draw order.
    """

    _POOL_FIRST = 300
    _POOL_LAST = 600
    _POOL_DOMAIN = 40
    _POOL_PHONE = 100

    def __init__(self, rng: np.random.Generator, config: PersonConfig, seed: int) -> None:
        super().__init__(rng)
        self.config = config
        faker = Faker(config.locale)
        faker.seed_instance(seed)
        self._first_male = [faker.first_name_male() for _ in range(self._POOL_FIRST)]
        self._first_female = [faker.first_name_female() for _ in range(self._POOL_FIRST)]
        self._last = [faker.last_name() for _ in range(self._POOL_LAST)]
        self._domains = [faker.free_email_domain() for _ in range(self._POOL_DOMAIN)]
        self._phones = [faker.phone_number() for _ in range(self._POOL_PHONE)]

    def sex(self) -> str:
        return weighted_choice(self.rng, self.config.sex)

    def race(self) -> str:
        return weighted_choice(self.rng, self.config.race)

    def age(self) -> int:
        weights = {g.label: g.weight for g in self.config.age_groups}
        label = weighted_choice(self.rng, weights)
        group = next(g for g in self.config.age_groups if g.label == label)
        return int(self.rng.integers(group.min, group.max + 1))

    def name(self, sex: str | None = None) -> dict[str, str]:
        sex = sex or self.sex()
        if sex == "F":
            first = self._first_female[int(self.rng.integers(len(self._first_female)))]
        else:
            first = self._first_male[int(self.rng.integers(len(self._first_male)))]
        return {"first": first, "last": self._last[int(self.rng.integers(len(self._last)))]}

    def email(self, first: str, last: str) -> str:
        digits = int(self.rng.integers(0, 100))
        domain = self._domains[int(self.rng.integers(len(self._domains)))]
        return f"{first.lower()}.{last.lower()}{digits}@{domain}"

    def phone(self) -> str:
        return self._phones[int(self.rng.integers(len(self._phones)))]

    def demographics(self) -> dict[str, object]:
        return {"sex": self.sex(), "race": self.race(), "age": self.age()}

    def person(self) -> dict[str, object]:
        demo = self.demographics()
        name = self.name(str(demo["sex"]))
        return {
            "first_name": name["first"],
            "last_name": name["last"],
            "sex": demo["sex"],
            "race": demo["race"],
            "age": demo["age"],
            "email": self.email(name["first"], name["last"]),
            "phone": self.phone(),
        }
