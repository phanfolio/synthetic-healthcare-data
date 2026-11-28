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
    """Generates synthetic identity, demographics, contact, and address.

    Numeric sampling (sex/race/age) uses the shared RNG stream; text attributes
    (names, phones, addresses) use a Faker instance seeded independently so the
    sequence is reproducible without coupling it to numeric draw order.
    """

    def __init__(self, rng: np.random.Generator, config: PersonConfig, seed: int) -> None:
        super().__init__(rng)
        self.config = config
        self._faker = Faker(config.locale)
        self._faker.seed_instance(seed)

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
        if sex == "M":
            first = self._faker.first_name_male()
        elif sex == "F":
            first = self._faker.first_name_female()
        else:
            first = self._faker.first_name()
        return {"first": first, "last": self._faker.last_name()}

    def email(self, first: str, last: str) -> str:
        digits = int(self.rng.integers(0, 100))
        domain = self._faker.free_email_domain()
        return f"{first.lower()}.{last.lower()}{digits}@{domain}"

    def phone(self) -> str:
        return self._faker.phone_number()

    def address(self) -> dict[str, str]:
        # NOTE: uncalibrated geography; ACS-calibrated locations are a follow-up.
        return {
            "street": self._faker.street_address(),
            "city": self._faker.city(),
            "state": self._faker.state_abbr(),
            "zip": self._faker.zipcode(),
        }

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
            "address": self.address(),
        }
