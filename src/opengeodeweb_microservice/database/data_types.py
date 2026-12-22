from typing import Literal, cast, get_args

GeodeImageType = Literal[
    "RasterImage2D",
    "RasterImage3D",
]
GeodePointMeshType = Literal[
    "PointSet2D",
    "PointSet3D",
]
GeodeEdgeMeshType = Literal[
    "EdgedCurve2D",
    "EdgedCurve3D",
]
GeodePolygonMeshType = Literal[
    "PolygonalSurface2D",
    "PolygonalSurface3D",
    "TriangulatedSurface2D",
    "TriangulatedSurface3D",
    "RegularGrid2D",
    "LightRegularGrid2D",
]
GeodePolyhedronMeshType = Literal[
    "PolyhedralSolid3D",
    "TetrahedralSolid3D",
    "HybridSolid3D",
    "RegularGrid3D",
    "LightRegularGrid3D",
]
GeodeMeshType = (
    Literal[
        "VertexSet",
        "Graph",
    ]
    | GeodePointMeshType
    | GeodeEdgeMeshType
    | GeodePolygonMeshType
    | GeodePolyhedronMeshType
)
GeodeModelType = Literal[
    "BRep",
    "Section",
    "StructuralModel",
    "CrossSection",
    "ImplicitStructuralModel",
    "ImplicitCrossSection",
    "HorizonStack3D",
    "Wire",
    "Well",
    "PhysicalProblem",
]
GeodeObjectType = GeodeImageType | GeodeMeshType | GeodeModelType


def _flatten_literal_args(literal: object) -> tuple[str, ...]:
    flattened: list[str] = []
    for arg in get_args(literal):
        if isinstance(arg, str):
            flattened.append(arg)
        else:
            flattened.extend(_flatten_literal_args(arg))
    return tuple(flattened)


GeodeObjectType_values = _flatten_literal_args(GeodeObjectType)


class InvalidGeodeObjectTypeError(ValueError):
    def __init__(self, value: str) -> None:
        super().__init__(
            f"Invalid GeodeObjectType: {value!r}. Must be one of {GeodeObjectType_values}"
        )


def geode_object_type(value: str) -> GeodeObjectType:
    if value not in GeodeObjectType_values:
        raise InvalidGeodeObjectTypeError(value)
    return cast("GeodeObjectType", value)


ViewerObjectType = Literal["image", "mesh", "model"]

ViewerElementsType = Literal["points", "edges", "polygons", "polyhedra", "default"]
