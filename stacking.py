# pylint: disable=invalid-name
"""
Intelligent UV Mapping — DUPLICATE ISLAND STACKING

Finds islands that are the same piece of geometry repeated, and lays their UVs
on top of each other so the repeats cost no texture space at all.

A weapon is the obvious case: the same screw appears twenty times, the same rail
segment eight times, and the two halves of a symmetric body are mirror copies.
Packed normally, every repeat claims its own patch of the texture. Stacked, they
share one, and the space freed goes to the parts that are actually unique — at
1K that is often the difference between a readable asset and a mushy one.

Neither Blender's packer nor the commercial ones do this automatically, because
it is not a packing problem: by the time the packer runs, the duplicates are
already separate shells and it has no way to know they were ever the same thing.
The information lives in the 3D geometry, which is where this looks.

The whole approach is built around being wrong safely. Matching geometry by
signature can produce false positives, and stacking two islands that are not
really identical corrupts the layout in a way that is hard to notice. So the
correspondence between two islands is built from geometry only — a face receives
the UVs of the face with the same shape, and a corner receives the UVs of the
corner in the same position of that face — and the result is then measured with
quantities that do not come from the copy itself: the UV continuity across the
target's interior edges, and the target's per-face distortion against its own 3D
shape. A candidate whose measurement gets worse is rolled back exactly and
counted as rejected. Nothing is ever left half-copied.
"""


import math

from .utils import loop_edge_index, loop_uv, polygon_loop_range, set_loop_uv


# Corner descriptors are built from 3D geometry alone, so two copies of the same
# face match on exactly the same numbers; anything above this is a different
# shape and the pair is refused rather than guessed.
DESCRIPTOR_EPS = 1e-3

# Two readings of the same face that differ in shape by less than this are
# treated as equally good, which is what happens on a square: all four corners
# have the same angle and the same edges. The tie is then settled with the rest
# of the island, never by the loop order.
SHAPE_TIE = 1e-6

# Quantization of the position term in the canonical walk. Fine enough to
# separate the faces of a grid or a cube, coarse enough that a translated copy
# of the same island lands in the same bucket.
POSITION_BUCKETS = 1024.0

# The rotation-invariant tie-break compares every face with every vertex of the
# island, which is quadratic. Above this many comparisons per island it is
# skipped and the walk falls back to the position term: quadrupling the cost of
# the whole operation to stack a handful of very large islands is a bad trade.
DISTANCE_BUDGET = 200000
DISTANCE_BUCKETS = 4096.0


class StackResult:
    """Duplicate groups found, islands stacked, and candidates rejected."""
    def __init__(self):
        self.groups = 0
        self.stacked = 0
        self.rejected = 0
        self.area_saved = 0.0
        self.notes = []


# =============================================================================
# Small vector maths — kept local so the module has no dependency of its own
# =============================================================================

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(a):
    return (_dot(a, a)) ** 0.5


def _distance(a, b):
    return _length(_sub(a, b))


def _angle_between(a, b):
    la = _length(a)
    lb = _length(b)
    if la <= 1e-12 or lb <= 1e-12:
        return 0.0
    cosine = _dot(a, b) / (la * lb)
    if cosine > 1.0:
        cosine = 1.0
    elif cosine < -1.0:
        cosine = -1.0
    return float(math.acos(cosine))


# =============================================================================
# Island description — shape first, position only as a tie-break
# =============================================================================

def _island_edge_lengths(faces, mesh_analysis):
    """
    The 3D edge lengths of every face of the island, in face order.

    Returns None when the analysis has no edge data, so the caller can fall
    back instead of inventing numbers.
    """
    edges_per_face = getattr(mesh_analysis, "edges_per_face", None) or []
    edge_lengths = getattr(mesh_analysis, "edge_lengths", None) or []

    out = []
    for fidx in faces:
        if fidx >= len(edges_per_face):
            return None
        edges = edges_per_face[fidx]
        if not edges:
            return None
        row = []
        for eidx in edges:
            if eidx < 0 or eidx >= len(edge_lengths):
                return None
            row.append(float(edge_lengths[eidx]))
        out.append(row)

    return out


def _internal_degrees(faces, mesh_analysis):
    """
    How many of each face's edges are shared with another face of the island.

    This is what tells a strip of quads from a fan: two islands can have the
    same areas and the same edge lengths and still be folded differently, and
    the fold shows up in who is glued to whom.
    """
    edges_per_face = getattr(mesh_analysis, "edges_per_face", None) or []
    faces_per_edge = getattr(mesh_analysis, "faces_per_edge", None) or []
    member = set(faces)

    internal = set()
    for fidx in faces:
        if fidx >= len(edges_per_face):
            return None
        for eidx in edges_per_face[fidx]:
            if eidx < 0 or eidx >= len(faces_per_edge):
                return None
            linked = faces_per_edge[eidx]
            if len(linked) == 2 and linked[0] in member and linked[1] in member:
                internal.add(eidx)

    return [sum(1 for eidx in edges_per_face[fidx] if eidx in internal)
            for fidx in faces]


def _shape_key(faces, mesh_analysis, buckets=64):
    """
    The part of the signature that carries the SHAPE, not just the areas.

    A 2x1 rectangle and a strip of the same area folded at 90 degrees have equal
    face areas, so an area-only signature calls them identical and the target
    then receives a square UV on a 4:1 face. The distribution of 3D edge lengths
    separates them, and the adjacency degrees separate a flat strip from a fan
    that happens to have the same edges.

    Both are normalized by the island's own total, so a translated, rotated or
    mirrored copy produces the same tuple.
    """
    lengths_by_face = _island_edge_lengths(faces, mesh_analysis)
    degrees = _internal_degrees(faces, mesh_analysis)

    if lengths_by_face is None or degrees is None:
        return ()

    lengths = sorted(value for row in lengths_by_face for value in row)
    total = sum(lengths)
    if total <= 1e-12 or not lengths:
        return ()

    quantized = tuple(
        int(round(value / total * buckets * len(lengths))) for value in lengths
    )

    return (quantized, tuple(sorted(degrees)))


def _island_signature(faces, mesh_analysis, buckets=64):
    """
    A value that is equal for islands of identical shape and almost never
    equal otherwise.

    Built from quantities that survive moving, rotating or mirroring the piece:
    how many faces, how much area, the distribution of face sizes, the
    distribution of edge lengths and the adjacency degrees. Position is
    deliberately absent — two screws at opposite ends of a gun are the same
    screw.

    Areas are bucketed rather than compared exactly because a mirrored or
    rotated copy accumulates float error, and an exact tuple would then never
    match.
    """
    areas = mesh_analysis.face_areas or []
    sizes = sorted(areas[f] for f in faces if f < len(areas))

    if not sizes:
        return None

    total = sum(sizes)
    if total <= 1e-12:
        return None

    # Quantize each face's share of the island, so the signature depends on
    # proportions rather than absolute scale error.
    quantized = tuple(
        int(round(size / total * buckets * len(sizes))) for size in sizes
    )

    return (len(faces), round(total, 6), quantized, _shape_key(faces, mesh_analysis))


def _island_points(faces, mesh_analysis):
    """3D positions of the island's vertices, each vertex once."""
    face_vertices = getattr(mesh_analysis, "face_vertices", None) or []
    positions = getattr(mesh_analysis, "vertex_positions", None) or []

    seen = set()
    points = []
    for fidx in faces:
        if fidx >= len(face_vertices):
            return None
        for vidx in face_vertices[fidx]:
            if vidx in seen:
                continue
            if vidx < 0 or vidx >= len(positions):
                return None
            seen.add(vidx)
            points.append(positions[vidx])

    return points or None


def _center_and_scale(points):
    """Centroid of a point set and a length to measure distances against."""
    if not points:
        return (0.0, 0.0, 0.0), 1.0

    count = float(len(points))
    center = (
        sum(p[0] for p in points) / count,
        sum(p[1] for p in points) / count,
        sum(p[2] for p in points) / count,
    )
    scale = max(_distance(p, center) for p in points)
    return center, max(scale, 1e-12)


def _canonical_face_order(faces, mesh_analysis):
    """
    A deterministic walk over the island's faces.

    Two copies of the same geometry must produce the same order, so the walk
    cannot depend on face index: those differ between copies. It starts at the
    largest face and, at every step, visits neighbours sorted by area. Ties are
    broken, in order, by the neighbour's own neighbour areas, by how the face
    sits among the island's geometry measured with DISTANCES (identical on a
    moved, rotated or mirrored copy, because a distance survives all three), and
    finally by its coordinates relative to the island centroid, which is what
    separates the faces of a piece that is symmetric enough to tie on distances.

    Without any of that the tie-break was the face index, and a copy whose faces
    are numbered differently paired each face with the wrong twin: the copy was
    written with the UVs of another face and the island came apart.

    Returns a list of face indices, or None when the walk is ambiguous.
    """
    areas = mesh_analysis.face_areas or []
    faces_per_edge = mesh_analysis.faces_per_edge or []
    centers = getattr(mesh_analysis, "face_centers", None) or []
    member = set(faces)

    adjacency = {f: [] for f in member}
    for face_list in faces_per_edge:
        if len(face_list) != 2:
            continue
        f1, f2 = face_list
        if f1 in member and f2 in member:
            adjacency[f1].append(f2)
            adjacency[f2].append(f1)

    def area_of(f):
        return areas[f] if f < len(areas) else 0.0

    def center_of(f):
        if f < len(centers):
            return centers[f]
        return (0.0, 0.0, 0.0)

    island_center, spread = _center_and_scale([center_of(f) for f in member])
    spread = max(spread, 1e-12)

    # Rotation/mirror-invariant description of where each face sits: the sorted
    # distances from its centre to every vertex of the island and to the centre
    # of every other face. Identical on any copy of the same piece.
    distance_keys = {}
    points = []
    seen = set()
    face_vertices = getattr(mesh_analysis, "face_vertices", None) or []
    positions = getattr(mesh_analysis, "vertex_positions", None) or []
    if face_vertices and positions and len(face_vertices) > max(member):
        for fidx in member:
            for vidx in face_vertices[fidx]:
                if vidx not in seen and 0 <= vidx < len(positions):
                    seen.add(vidx)
                    points.append(positions[vidx])

    if points and len(member) * (len(member) + len(points)) <= DISTANCE_BUDGET:
        bucket = DISTANCE_BUCKETS / spread
        for fidx in member:
            here = center_of(fidx)
            distances = [_distance(here, point) for point in points]
            distances += [_distance(here, center_of(other))
                          for other in member if other != fidx]
            distances.sort()
            distance_keys[fidx] = tuple(int(round(value * bucket)) for value in distances)

    def position_of(f):
        center = center_of(f)
        return tuple(
            int(round((center[i] - island_center[i]) / spread * POSITION_BUCKETS))
            for i in range(3)
        )

    def rank(f):
        neighbours = sorted((area_of(n) for n in adjacency.get(f, ())), reverse=True)
        return (
            -area_of(f),
            tuple(-a for a in neighbours[:4]),
            distance_keys.get(f, ()),
            position_of(f),
        )

    start = min(member, key=lambda f: (rank(f), f))

    order = [start]
    seen = {start}
    frontier = [start]

    while frontier:
        current = frontier.pop(0)
        for neighbour in sorted(adjacency.get(current, ()), key=lambda f: (rank(f), f)):
            if neighbour not in seen:
                seen.add(neighbour)
                order.append(neighbour)
                frontier.append(neighbour)

    if len(order) != len(member):
        # Disconnected: the island is not one piece, so the walk cannot cover
        # it and any correspondence built from it would be nonsense.
        return None

    return order


# =============================================================================
# Corner correspondence — a corner must meet the corner in the same place
# =============================================================================

def _face_corner_points(fidx, mesh_analysis):
    """3D positions of a face's corners, in loop order."""
    face_vertices = getattr(mesh_analysis, "face_vertices", None) or []
    positions = getattr(mesh_analysis, "vertex_positions", None) or []

    if fidx >= len(face_vertices):
        return None

    points = []
    for vidx in face_vertices[fidx]:
        if vidx < 0 or vidx >= len(positions):
            return None
        points.append(positions[vidx])

    return points if len(points) >= 3 else None


def _face_vertex_list(fidx, mesh_analysis):
    """Vertex indices of a face, in loop order."""
    face_vertices = getattr(mesh_analysis, "face_vertices", None) or []
    if fidx < 0 or fidx >= len(face_vertices):
        return None
    verts = face_vertices[fidx]
    if len(verts) < 3:
        return None
    return tuple(int(v) for v in verts)


def _corner_descriptors(points):
    """
    Per corner of one face: (interior angle, previous edge share, next edge
    share), with the edges normalized by the face perimeter.

    Read from 3D geometry only, so the same corner of two copies carries the
    same numbers whatever the loop start or the winding of the copy.
    """
    count = len(points)
    if count < 3:
        return None

    lengths = [
        _distance(points[k], points[(k + 1) % count]) for k in range(count)
    ]
    perimeter = sum(lengths)
    if perimeter <= 1e-12:
        return None

    out = []
    for k in range(count):
        previous = points[(k - 1) % count]
        current = points[k]
        following = points[(k + 1) % count]
        angle = _angle_between(_sub(previous, current), _sub(following, current))
        out.append((angle,
                    lengths[(k - 1) % count] / perimeter,
                    lengths[k] / perimeter))

    return out


def _corner_candidates(source_points, target_points, source_descriptors,
                       target_descriptors, source_center, target_center, scale):
    """
    Every way of walking the source face that fits the target face's shape.

    A loop may start at any corner and may run either way round, so the same face
    offers up to twice as many readings as it has corners. The ones whose corners
    disagree in shape with the target's are dropped. The rest come back cheapest
    first: on a face whose angles and edges are all equal — a square — shape
    cannot choose between them, and the choice has to come from the island.

    Returns a list of (shape cost, position cost, mapping), or None.
    """
    count = len(target_descriptors)
    if count < 3 or len(source_descriptors) != count:
        return None
    if len(source_points) != count or len(target_points) != count:
        return None

    scored = []
    best_shape = None
    for direction in (1, -1):
        for offset in range(count):
            shape_cost = 0.0
            place_cost = 0.0
            mapping = []
            for k in range(count):
                src_k = (offset + direction * k) % count
                mapping.append(src_k)

                t_angle, t_prev, t_next = target_descriptors[k]
                s_angle, s_prev, s_next = source_descriptors[src_k]
                if direction == -1:
                    s_prev, s_next = s_next, s_prev
                shape_cost = max(
                    shape_cost,
                    abs(t_angle - s_angle),
                    abs(t_prev - s_prev),
                    abs(t_next - s_next),
                )
                place_cost += _distance(
                    _sub(target_points[k], target_center),
                    _sub(source_points[src_k], source_center),
                )

            scored.append((round(shape_cost, 6), round(place_cost / scale, 6), mapping))
            if best_shape is None or shape_cost < best_shape:
                best_shape = shape_cost

    if best_shape is None or best_shape > DESCRIPTOR_EPS:
        return None

    kept = [item for item in scored if item[0] <= best_shape + SHAPE_TIE]
    kept.sort(key=lambda item: (item[0], item[1]))
    return kept


def _distance_disagreement(vertex_pairs, positions, scale):
    """
    How much a vertex correspondence stretches the piece's own distances.

    A correspondence that comes from moving, rotating or mirroring the piece
    preserves every distance; one that comes from pairing arbitrary corners does
    not. This is the number that tells them apart, and it is blind to where the
    two copies sit, so a rotated or mirrored duplicate scores the same as a
    translated one.
    """
    pairs = sorted(vertex_pairs)
    if len(pairs) > 48:
        step = len(pairs) / 48.0
        pairs = [pairs[int(index * step)] for index in range(48)]

    worst = 0.0
    for index, (source_vertex, target_vertex) in enumerate(pairs):
        if source_vertex >= len(positions) or target_vertex >= len(positions):
            return float("inf")
        here = positions[source_vertex]
        there = positions[target_vertex]
        for other_source, other_target in pairs[index + 1:]:
            if other_source >= len(positions) or other_target >= len(positions):
                return float("inf")
            source_length = _distance(here, positions[other_source])
            target_length = _distance(there, positions[other_target])
            worst = max(worst, abs(source_length - target_length))

    return worst / max(scale, 1e-12)


def _island_corner_assignment(source_vertices, target_vertices, candidates,
                              positions, scale):
    """
    The corner mapping of every face of the target, chosen so the island holds
    together.

    Each face on its own is ambiguous: a square has four corners that shape
    cannot tell apart, and a cube face has four more. Choosing them one face at a
    time is what wrote the UV of one corner onto another and tore the island. So
    the faces are walked in order and every mapping has to agree with the corner
    correspondences the faces before it already fixed — the same source vertex
    cannot be two different target vertices. Among the assignments that survive,
    the one that best preserves distances wins; the position cost of the seed
    face is the last tie-break, which is what keeps two copies listed in a
    different order reading as a plain translation when a symmetric piece offers
    several equally valid readings.

    Returns a list of mappings, one per target face, or None when no assignment
    holds together.
    """
    if not candidates:
        return None

    total_faces = len(candidates)
    best = None

    for seed in candidates[0]:
        seed_place = seed[1]
        seed_map = {}
        seed_valid = True
        for corner, src_corner in enumerate(seed[2]):
            src_vertex = source_vertices[0][src_corner]
            target_vertex = target_vertices[0][corner]
            if seed_map.get(src_vertex, target_vertex) != target_vertex:
                seed_valid = False
                break
            seed_map[src_vertex] = target_vertex
        if not seed_valid or len(set(seed_map.values())) != len(seed_map):
            continue

        used_steps = [0]
        max_steps = 256
        seed_best = None

        def _search(pos, vmap, acc_mappings):
            nonlocal seed_best
            if pos >= total_faces:
                score = _distance_disagreement(vmap.items(), positions, scale)
                key = (round(score, 6), round(seed_place, 6))
                if seed_best is None or key < seed_best[0]:
                    seed_best = (key, list(acc_mappings))
                return score <= 1e-6

            for _shape, _place, mapping in candidates[pos]:
                if used_steps[0] >= max_steps:
                    return False
                used_steps[0] += 1

                trial = dict(vmap)
                consistent = True
                for corner, src_corner in enumerate(mapping):
                    src_vertex = source_vertices[pos][src_corner]
                    target_vertex = target_vertices[pos][corner]
                    if trial.get(src_vertex, target_vertex) != target_vertex:
                        consistent = False
                        break
                    trial[src_vertex] = target_vertex
                if not consistent or len(set(trial.values())) != len(trial):
                    continue

                acc_mappings.append(mapping)
                found_exact = _search(pos + 1, trial, acc_mappings)
                acc_mappings.pop()
                if found_exact:
                    return True
            return False

        _search(1, seed_map, [seed[2]])
        if seed_best is not None and (best is None or seed_best[0] < best[0]):
            best = seed_best

    if best is None:
        return None

    return best[1]


# =============================================================================
# Verification — measured on quantities the copy does not provide
# =============================================================================

class _LoopTopology:
    """
    Loop and polygon indices read once per call.

    The verification runs before and after every write, so it must not walk the
    whole mesh each time: on an asset with seven hundred islands that would cost
    more than the stacking itself.
    """

    def __init__(self, mesh):
        polygons = mesh.polygons
        loop_count = len(mesh.loops)
        face_count = len(polygons)

        starts = [0] * face_count
        totals = [0] * face_count
        face_verts = [()] * face_count
        loop_next = [0] * loop_count

        for poly in polygons:
            idx = int(getattr(poly, "index", 0) or 0)
            if idx < 0 or idx >= face_count:
                continue
            start, end = polygon_loop_range(poly)
            start = max(0, min(start, loop_count))
            end = max(start, min(end, loop_count))
            starts[idx] = start
            totals[idx] = end - start
            try:
                face_verts[idx] = tuple(int(v) for v in poly.vertices)
            except (AttributeError, TypeError):
                face_verts[idx] = ()
            size = end - start
            for k in range(size):
                loop_next[start + k] = start + ((k + 1) % size)

        self.starts = starts
        self.totals = totals
        self.face_verts = face_verts
        self.loop_next = loop_next
        self.loop_edge = [loop_edge_index(item) for item in mesh.loops]
        self.positions = [tuple(float(x) for x in vert.co) for vert in mesh.vertices]


def _continuity_breaks(topology, uv_layer, faces, tolerance=1e-7):
    """
    (interior edges, edges whose two UV ends disagree) for one island.

    This is read from the UV layer but is not a restatement of the write: it
    asks whether the target island still hangs together after the copy, which
    the write itself never checks.
    """
    by_edge = {}
    for fidx in faces:
        if fidx >= len(topology.starts):
            continue
        start = topology.starts[fidx]
        size = topology.totals[fidx]
        for k in range(size):
            loop_index = start + k
            by_edge.setdefault(topology.loop_edge[loop_index], []).append(loop_index)

    total = 0
    broken = 0
    for loops in by_edge.values():
        if len(loops) != 2:
            continue
        total += 1
        first, second = loops
        a0 = loop_uv(uv_layer, first) or (0.0, 0.0)
        a1 = loop_uv(uv_layer, topology.loop_next[first]) or (0.0, 0.0)
        b0 = loop_uv(uv_layer, second) or (0.0, 0.0)
        b1 = loop_uv(uv_layer, topology.loop_next[second]) or (0.0, 0.0)

        same = (abs(a0[0] - b0[0]) <= tolerance and abs(a0[1] - b0[1]) <= tolerance
                and abs(a1[0] - b1[0]) <= tolerance
                and abs(a1[1] - b1[1]) <= tolerance)
        flipped = (abs(a0[0] - b1[0]) <= tolerance
                   and abs(a0[1] - b1[1]) <= tolerance
                   and abs(a1[0] - b0[0]) <= tolerance
                   and abs(a1[1] - b0[1]) <= tolerance)
        if not (same or flipped):
            broken += 1

    return total, broken


def _face_shape_error(topology, uv_layer, fidx):
    """
    Worst disagreement between a face's UV shape and its 3D shape.

    Both edge-length vectors are normalized by their own perimeter, so the
    number is a pure shape comparison: it does not care where the face is, how
    big it is or how it is rotated, only whether the UV cell has the proportions
    the geometry has. A square UV on a 4:1 face scores high; a correct copy of
    the same face scores zero.
    """
    if fidx >= len(topology.starts):
        return 1.0

    start = topology.starts[fidx]
    size = topology.totals[fidx]
    verts = topology.face_verts[fidx]
    if size < 3 or len(verts) != size:
        return 1.0

    lengths_3d = []
    lengths_uv = []
    for k in range(size):
        a = topology.positions[verts[k]] if verts[k] < len(topology.positions) else None
        b = (topology.positions[verts[(k + 1) % size]]
             if verts[(k + 1) % size] < len(topology.positions) else None)
        if a is None or b is None:
            return 1.0
        lengths_3d.append(_distance(a, b))

        uv_a = loop_uv(uv_layer, start + k) or (0.0, 0.0)
        uv_b = loop_uv(uv_layer, start + ((k + 1) % size)) or (0.0, 0.0)
        lengths_uv.append(_distance((uv_a[0], uv_a[1], 0.0), (uv_b[0], uv_b[1], 0.0)))

    total_3d = sum(lengths_3d)
    total_uv = sum(lengths_uv)
    if total_3d <= 1e-12 or total_uv <= 1e-12:
        return 1.0

    return max(
        abs(lengths_3d[k] / total_3d - lengths_uv[k] / total_uv)
        for k in range(size)
    )


def _island_quality(topology, uv_layer, faces):
    """(broken interior edges, worst per-face shape error) for one island."""
    _total, broken = _continuity_breaks(topology, uv_layer, faces)
    worst = 0.0
    for fidx in faces:
        worst = max(worst, _face_shape_error(topology, uv_layer, fidx))
    return broken, worst


# =============================================================================
# UV reading, writing and measuring
# =============================================================================

def _read_island_uvs(mesh, uv_layer, order):
    """UV coordinates of every loop, in canonical face order."""
    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    out = []

    for fidx in order:
        start, end = polygon_loop_range(polygons[fidx])
        face_uvs = []
        for i in range(start, min(end, loop_count)):
            uv = loop_uv(uv_layer, i)
            face_uvs.append(uv if uv is not None else (0.0, 0.0))
        out.append(face_uvs)

    return out


def _polygon_area(points):
    if len(points) < 3:
        return 0.0
    total = 0.0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def _restore_uvs(mesh, uv_layer, order, previous):
    """Puts an island's UVs back exactly as they were."""
    polygons = mesh.polygons
    loop_count = len(mesh.loops)

    for face_pos, fidx in enumerate(order):
        start, end = polygon_loop_range(polygons[fidx])
        for corner, i in enumerate(range(start, min(end, loop_count))):
            if corner < len(previous[face_pos]):
                u, v = previous[face_pos][corner]
                set_loop_uv(uv_layer, i, u, v)


def stack_duplicates(mesh, uv_layer, island_analysis, mesh_analysis,
                     tolerance=0.02, report=None):
    """
    Copies one island's UVs onto every island that is the same shape.

    Returns a StackResult. Nothing is changed for a group that fails
    verification.
    """
    result = StackResult()
    islands = getattr(island_analysis, "islands", None) or []

    if len(islands) < 2 or uv_layer is None:
        return result

    def say(level, message):
        if report:
            report(level, message)

    # Group by signature.
    groups = {}
    for record in islands:
        faces = record.get("faces", [])
        if len(faces) < 2:
            continue

        signature = _island_signature(faces, mesh_analysis)
        if signature is None:
            continue

        groups.setdefault(signature, []).append(record)

    polygons = mesh.polygons
    loop_count = len(mesh.loops)

    # The copy is accepted only when the target's own distortion and its own UV
    # continuity do not get worse: a wrong correspondence shows up there, while
    # comparing the copy with the source would only compare the write with
    # itself.
    shape_tolerance = max(float(tolerance), 1e-4)

    topology = None

    for signature, members in groups.items():
        if len(members) < 2:
            continue

        orders = []
        usable = True
        for record in members:
            order = _canonical_face_order(record["faces"], mesh_analysis)
            if order is None:
                usable = False
                break
            orders.append(order)

        if not usable:
            continue

        # Every copy must have the same loop layout face for face, or the UVs
        # cannot be transferred corner to corner.
        reference_shape = [
            polygons[f].loop_total for f in orders[0]
        ]
        if any(
            [polygons[f].loop_total for f in order] != reference_shape
            for order in orders[1:]
        ):
            continue

        result.groups += 1

        source_order = orders[0]
        source_uvs = _read_island_uvs(mesh, uv_layer, source_order)
        source_area = sum(_polygon_area(face) for face in source_uvs)

        if source_area <= 1e-12:
            continue

        source_points = _island_points(source_order, mesh_analysis)
        source_corners = [_face_corner_points(f, mesh_analysis) for f in source_order]
        if source_points is None or any(points is None for points in source_corners):
            # Without positions the corner correspondence cannot be built, and
            # copying by loop position is exactly the bug this replaces.
            continue
        source_descriptors = [_corner_descriptors(p) for p in source_corners]
        if any(desc is None for desc in source_descriptors):
            continue
        source_center, source_scale = _center_and_scale(source_points)
        source_vertices = [_face_vertex_list(f, mesh_analysis) for f in source_order]
        if any(verts is None for verts in source_vertices):
            continue
        positions = getattr(mesh_analysis, "vertex_positions", None) or []

        if topology is None:
            topology = _LoopTopology(mesh)
        source_shape = _island_quality(topology, uv_layer, source_order)[1]

        for order in orders[1:]:
            target_points = _island_points(order, mesh_analysis)
            target_corners = [_face_corner_points(f, mesh_analysis) for f in order]
            target_descriptors = [
                None if points is None else _corner_descriptors(points)
                for points in target_corners
            ]
            if (target_points is None
                    or any(points is None for points in target_corners)
                    or any(desc is None for desc in target_descriptors)):
                result.rejected += 1
                continue

            target_center, target_scale = _center_and_scale(target_points)
            scale = max(source_scale, target_scale)
            target_vertices = [_face_vertex_list(f, mesh_analysis) for f in order]

            # Build the whole correspondence before touching a single UV, so a
            # pair that cannot be aligned leaves nothing behind.
            candidates = []
            aligned = all(verts is not None for verts in target_vertices)
            if aligned:
                for face_pos in range(len(order)):
                    readings = _corner_candidates(
                        source_corners[face_pos], target_corners[face_pos],
                        source_descriptors[face_pos], target_descriptors[face_pos],
                        source_center, target_center, scale,
                    )
                    if readings is None:
                        aligned = False
                        break
                    candidates.append(readings)

            mappings = None
            if aligned:
                mappings = _island_corner_assignment(
                    source_vertices, target_vertices, candidates, positions, scale)

            writes = []
            if mappings is not None:
                for face_pos, fidx in enumerate(order):
                    mapping = mappings[face_pos]
                    start, end = polygon_loop_range(polygons[fidx])
                    face_loops = range(start, min(end, loop_count))
                    if len(face_loops) != len(mapping):
                        # A partial copy is worse than no copy: the face would
                        # keep some of its own corners and take the rest from the
                        # source.
                        writes = []
                        break

                    for corner, i in enumerate(face_loops):
                        src_corner = mapping[corner]
                        if src_corner >= len(source_uvs[face_pos]):
                            writes = []
                            break
                        u, v = source_uvs[face_pos][src_corner]
                        writes.append((i, u, v))

                    if not writes:
                        break

            if not writes:
                result.rejected += 1
                continue

            previous = _read_island_uvs(mesh, uv_layer, order)
            broken_before, shape_before = _island_quality(topology, uv_layer, order)

            for i, u, v in writes:
                set_loop_uv(uv_layer, i, u, v)

            broken_after, shape_after = _island_quality(topology, uv_layer, order)

            worsened_continuity = broken_after > broken_before
            worsened_shape = shape_after > max(shape_before, source_shape) + shape_tolerance

            if worsened_continuity or worsened_shape:
                _restore_uvs(mesh, uv_layer, order, previous)
                result.rejected += 1
                continue

            result.stacked += 1
            result.area_saved += source_area

    if result.stacked:
        say(
            "INFO",
            f"Stacked {result.stacked} duplicate islands across "
            f"{result.groups} groups, freeing {result.area_saved * 100.0:.1f}% "
            "of the UV square."
            + (
                f" {result.rejected} candidates failed verification and were "
                "left alone."
                if result.rejected else ""
            )
        )
    elif result.groups:
        say(
            "INFO",
            f"{result.groups} groups of similar islands found, none could be "
            "stacked safely."
        )

    return result
