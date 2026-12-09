from dataclasses import dataclass


@dataclass
class Inner:
    values: list[int]


@dataclass
class Outer:
    name: str
    content: str
    inner: Inner
