"""
Hex Grid System - Odd-Q Offset Coordinate System
=================================================
Implements a hexagonal grid using odd-q (odd columns shifted) offset coordinates.
Provides coordinate conversion, neighbor lookup, distance calculation, and line-of-sight.

Reference: Red Blob Games - Hexagonal Grids
Coordinate system: Odd-Q offset (columns are vertical, odd columns shifted down)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple, Dict, Set
import math


# ============================================================
# COORDINATE SYSTEMS
# ============================================================

@dataclass(frozen=True)
class OffsetCoord:
    """Odd-Q offset coordinate (col, row)."""
    col: int
    row: int

    def __hash__(self):
        return hash((self.col, self.row))

    def __eq__(self, other):
        if not isinstance(other, OffsetCoord):
            return False
        return self.col == other.col and self.row == other.row


@dataclass(frozen=True)
class CubeCoord:
    """Cube coordinate (q, r, s) where q + r + s = 0."""
    q: int
    r: int
    s: int

    def __post_init__(self):
        assert self.q + self.r + self.s == 0, f"Invalid cube coord: {self.q}+{self.r}+{self.s}!=0"

    def __hash__(self):
        return hash((self.q, self.r, self.s))

    def __eq__(self, other):
        if not isinstance(other, CubeCoord):
            return False
        return self.q == other.q and self.r == other.r and self.s == other.s


@dataclass(frozen=True)
class AxialCoord:
    """Axial coordinate (q, r). s is derived as -q-r."""
    q: int
    r: int

    @property
    def s(self) -> int:
        return -self.q - self.r

    def to_cube(self) -> CubeCoord:
        return CubeCoord(self.q, self.r, self.s)


# ============================================================
# COORDINATE CONVERSION
# ============================================================

def offset_to_cube(offset: OffsetCoord) -> CubeCoord:
    """Convert odd-q offset to cube coordinates."""
    q = offset.col
    r = offset.row - (offset.col - (offset.col & 1)) // 2
    s = -q - r
    return CubeCoord(q, r, s)


def cube_to_offset(cube: CubeCoord) -> OffsetCoord:
    """Convert cube to odd-q offset coordinates."""
    col = cube.q
    row = cube.r + (cube.q - (cube.q & 1)) // 2
    return OffsetCoord(col, row)


def offset_to_axial(offset: OffsetCoord) -> AxialCoord:
    """Convert odd-q offset to axial coordinates."""
    q = offset.col
    r = offset.row - (offset.col - (offset.col & 1)) // 2
    return AxialCoord(q, r)


def axial_to_offset(axial: AxialCoord) -> OffsetCoord:
    """Convert axial to odd-q offset coordinates."""
    col = axial.q
    row = axial.r + (axial.q - (axial.q & 1)) // 2
    return OffsetCoord(col, row)


# ============================================================
# HEX DIRECTIONS & NEIGHBORS
# ============================================================

# Cube direction vectors for 6 hex neighbors
CUBE_DIRECTIONS = [
    CubeCoord(+1, -1, 0),  # East
    CubeCoord(+1, 0, -1),  # NE
    CubeCoord(0, +1, -1),  # NW
    CubeCoord(-1, +1, 0),  # West
    CubeCoord(-1, 0, +1),  # SW
    CubeCoord(0, -1, +1),  # SE
]

# Offset neighbor lookup tables (odd-q)
OFFSET_NEIGHBORS_EVEN_COL = [
    (1, 0), (1, -1), (0, -1), (-1, 0), (-1, -1), (0, 1)  # E, NE, N, W, NW, S... adjusted for odd-q
]

OFFSET_NEIGHBORS_ODD_COL = [
    (1, 1), (1, 0), (0, -1), (-1, 1), (-1, 0), (0, 1)
]


def cube_neighbor(cube: CubeCoord, direction: int) -> CubeCoord:
    """Get neighbor in given direction (0-5)."""
    d = CUBE_DIRECTIONS[direction]
    return CubeCoord(cube.q + d.q, cube.r + d.r, cube.s + d.s)


def cube_neighbors(cube: CubeCoord) -> List[CubeCoord]:
    """Get all 6 neighbors of a cube coordinate."""
    return [cube_neighbor(cube, i) for i in range(6)]


def offset_neighbors(offset: OffsetCoord) -> List[OffsetCoord]:
    """Get all 6 neighbors of an offset coordinate."""
    cube = offset_to_cube(offset)
    return [cube_to_offset(n) for n in cube_neighbors(cube)]


# ============================================================
# DISTANCE CALCULATIONS
# ============================================================

def cube_distance(a: CubeCoord, b: CubeCoord) -> int:
    """Manhattan distance between two cube coordinates."""
    return max(abs(a.q - b.q), abs(a.r - b.r), abs(a.s - b.s))


def offset_distance(a: OffsetCoord, b: OffsetCoord) -> int:
    """Distance between two offset coordinates."""
    ca = offset_to_cube(a)
    cb = offset_to_cube(b)
    return cube_distance(ca, cb)


# ============================================================
# HEX GRID CLASS
# ============================================================

class TileType(Enum):
    EMPTY = 0
    BLOCKED = 1
    SPAWN_PLAYER = 2
    SPAWN_ENEMY = 3


@dataclass
class HexTile:
    """Represents a single hex tile on the grid."""
    coord: OffsetCoord
    tile_type: TileType = TileType.EMPTY
    occupant_id: Optional[str] = None  # Unit ID occupying this tile
    elevation: int = 0
    metadata: Dict = field(default_factory=dict)

    @property
    def is_walkable(self) -> bool:
        return self.tile_type != TileType.BLOCKED and self.occupant_id is None

    @property
    def is_occupied(self) -> bool:
        return self.occupant_id is not None


class HexGrid:
    """
    Hex Grid (Odd-Q Offset)
    
    Standard auto-battler board: 7 columns x 4 rows per side = 7x8 total
    Coordinate system: (col, row) where col=0..6, row=0..7
    
    The grid is the single source of truth for unit positions.
    All position queries go through this class.
    """

    def __init__(self, width: int = 7, height: int = 8):
        self.width = width
        self.height = height
        self._tiles: Dict[OffsetCoord, HexTile] = {}
        self._unit_positions: Dict[str, OffsetCoord] = {}  # unit_id -> position
        self._initialize_grid()

    def _initialize_grid(self):
        """Create all tiles for the grid."""
        for col in range(self.width):
            for row in range(self.height):
                coord = OffsetCoord(col, row)
                self._tiles[coord] = HexTile(coord=coord)

    # --- Query Methods ---

    def is_valid(self, coord: OffsetCoord) -> bool:
        """Check if coordinate is within grid bounds."""
        return 0 <= coord.col < self.width and 0 <= coord.row < self.height

    def get_tile(self, coord: OffsetCoord) -> Optional[HexTile]:
        """Get tile at coordinate."""
        return self._tiles.get(coord)

    def is_walkable(self, coord: OffsetCoord) -> bool:
        """Check if tile exists and is walkable."""
        tile = self.get_tile(coord)
        return tile is not None and tile.is_walkable

    def is_occupied(self, coord: OffsetCoord) -> bool:
        """Check if tile is occupied by a unit."""
        tile = self.get_tile(coord)
        return tile is not None and tile.is_occupied

    def get_unit_position(self, unit_id: str) -> Optional[OffsetCoord]:
        """Get the position of a unit."""
        return self._unit_positions.get(unit_id)

    def get_unit_at(self, coord: OffsetCoord) -> Optional[str]:
        """Get unit ID at a coordinate."""
        tile = self.get_tile(coord)
        if tile:
            return tile.occupant_id
        return None

    def get_walkable_neighbors(self, coord: OffsetCoord) -> List[OffsetCoord]:
        """Get all walkable neighbors of a coordinate."""
        neighbors = offset_neighbors(coord)
        return [n for n in neighbors if self.is_valid(n) and self.is_walkable(n)]

    def get_all_neighbors(self, coord: OffsetCoord) -> List[OffsetCoord]:
        """Get all valid neighbors (including occupied)."""
        neighbors = offset_neighbors(coord)
        return [n for n in neighbors if self.is_valid(n)]

    def distance(self, a: OffsetCoord, b: OffsetCoord) -> int:
        """Get hex distance between two coordinates."""
        return offset_distance(a, b)

    def get_tiles_in_range(self, center: OffsetCoord, radius: int) -> List[OffsetCoord]:
        """Get all valid tiles within radius of center."""
        center_cube = offset_to_cube(center)
        results = []
        for q in range(-radius, radius + 1):
            for r in range(max(-radius, -q - radius), min(radius, -q + radius) + 1):
                s = -q - r
                cube = CubeCoord(center_cube.q + q, center_cube.r + r, center_cube.s + s)
                offset = cube_to_offset(cube)
                if self.is_valid(offset):
                    results.append(offset)
        return results

    # --- Mutation Methods (Server Authority Only) ---

    def place_unit(self, unit_id: str, coord: OffsetCoord) -> bool:
        """
        Place a unit on the grid. Returns True if successful.
        Fails if tile is not walkable or out of bounds.
        """
        if not self.is_valid(coord):
            return False
        tile = self._tiles[coord]
        if tile.occupant_id is not None:
            return False
        if tile.tile_type == TileType.BLOCKED:
            return False

        # Remove from previous position if exists
        if unit_id in self._unit_positions:
            old_coord = self._unit_positions[unit_id]
            self._tiles[old_coord].occupant_id = None

        tile.occupant_id = unit_id
        self._unit_positions[unit_id] = coord
        return True

    def move_unit(self, unit_id: str, to_coord: OffsetCoord) -> bool:
        """
        Move a unit to a new position. Returns True if successful.
        The target tile must be walkable.
        """
        if unit_id not in self._unit_positions:
            return False
        if not self.is_valid(to_coord):
            return False

        tile = self._tiles[to_coord]
        if not tile.is_walkable:
            return False

        # Clear old position
        old_coord = self._unit_positions[unit_id]
        self._tiles[old_coord].occupant_id = None

        # Set new position
        tile.occupant_id = unit_id
        self._unit_positions[unit_id] = to_coord
        return True

    def remove_unit(self, unit_id: str) -> bool:
        """Remove a unit from the grid."""
        if unit_id not in self._unit_positions:
            return False
        coord = self._unit_positions[unit_id]
        self._tiles[coord].occupant_id = None
        del self._unit_positions[unit_id]
        return True

    def set_tile_type(self, coord: OffsetCoord, tile_type: TileType):
        """Set the type of a tile (e.g., mark as blocked)."""
        if self.is_valid(coord):
            self._tiles[coord].tile_type = tile_type

    def clear(self):
        """Clear all units from the grid."""
        for tile in self._tiles.values():
            tile.occupant_id = None
        self._unit_positions.clear()

    # --- Serialization ---

    def serialize(self) -> Dict:
        """Serialize grid state for network transmission."""
        tiles_data = {}
        for coord, tile in self._tiles.items():
            if tile.occupant_id or tile.tile_type != TileType.EMPTY:
                tiles_data[f"{coord.col},{coord.row}"] = {
                    "type": tile.tile_type.value,
                    "occupant": tile.occupant_id,
                    "elevation": tile.elevation,
                }
        return {
            "width": self.width,
            "height": self.height,
            "tiles": tiles_data,
            "unit_positions": {
                uid: {"col": pos.col, "row": pos.row}
                for uid, pos in self._unit_positions.items()
            }
        }

    @classmethod
    def deserialize(cls, data: Dict) -> "HexGrid":
        """Deserialize grid state."""
        grid = cls(data["width"], data["height"])
        for key, tile_data in data.get("tiles", {}).items():
            col, row = map(int, key.split(","))
            coord = OffsetCoord(col, row)
            tile = grid._tiles[coord]
            tile.tile_type = TileType(tile_data["type"])
            tile.occupant_id = tile_data.get("occupant")
            tile.elevation = tile_data.get("elevation", 0)
        for uid, pos_data in data.get("unit_positions", {}).items():
            grid._unit_positions[uid] = OffsetCoord(pos_data["col"], pos_data["row"])
        return grid

    def __repr__(self):
        return f"HexGrid({self.width}x{self.height}, units={len(self._unit_positions)})"
