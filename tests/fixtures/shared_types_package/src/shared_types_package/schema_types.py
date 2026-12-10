"""Shared types of the fixture package, as generate_schema_types.js writes them"""

from dataclasses import dataclass

from dataclasses_json import DataClassJsonMixin

from opengeodeweb_microservice.schemas import print_dataclass


@dataclass
class Color(DataClassJsonMixin):
    def __post_init__(self) -> None:
        print_dataclass(self)

    blue: int
    green: int
    red: int


@dataclass
class Size(DataClassJsonMixin):
    def __post_init__(self) -> None:
        print_dataclass(self)

    height: float
    width: float


@dataclass
class Extent(DataClassJsonMixin):
    def __post_init__(self) -> None:
        print_dataclass(self)

    height: float
    width: float
