"""
Job Dependency Scheduler.

Given jobs and prerequisite relationships, return a valid execution order.

Core data structures:
    - dict adjacency list: prerequisite -> jobs unlocked by that prerequisite
    - dict indegree      : job -> number of unmet prerequisites
    - deque queue        : FIFO ready jobs for the plain topological sort
    - heap               : deterministic "smallest id first" or priority-ready mode

Complexities:
    - Build graph: O(V + E)
    - Schedule  : O(V + E) with deque, O((V + E) log V) with heap ordering
    - Add edge  : O(1), or O(V + E) if validating that the new edge is acyclic

Follow-ups covered:
    - Detect cycle
    - Pick the smallest ready job id first
    - Prioritize high-priority ready jobs
    - Dynamically add dependencies without corrupting scheduler state
"""

from __future__ import annotations

import heapq
from collections import deque
from collections.abc import Hashable, Iterable, Mapping
from typing import Any

JobId = Hashable
Dependency = tuple[JobId, JobId]  # (prerequisite, dependent)


class CycleError(ValueError):
    """Raised when the dependency graph cannot be scheduled."""

    def __init__(
        self,
        message: str = "dependency graph contains a cycle",
        remaining_jobs: Iterable[JobId] = (),
    ) -> None:
        super().__init__(message)
        self.remaining_jobs = tuple(remaining_jobs)


class JobDependencyScheduler:
    """Mutable dependency scheduler using Kahn's topological sort.

    A dependency `(a, b)` means "run job `a` before job `b`".
    Scheduling copies `indegree`, so calling `execution_order()` is read-only and
    may be repeated after adding/removing jobs or dependencies.
    """

    def __init__(
        self,
        jobs: Iterable[JobId] = (),
        dependencies: Iterable[Dependency] = (),
        priorities: Mapping[JobId, int] | None = None,
    ) -> None:
        self._graph: dict[JobId, list[JobId]] = {}
        self._indegree: dict[JobId, int] = {}
        self._priorities: dict[JobId, int] = {}
        self._edges: set[Dependency] = set()
        self._position: dict[JobId, int] = {}
        self._next_position = 0

        priority_map = priorities or {}
        for job in jobs:
            self.add_job(job, priority=priority_map.get(job, 0))
        for job, priority in priority_map.items():
            self.add_job(job, priority=priority)
        for prerequisite, dependent in dependencies:
            # Batch construction may intentionally include a cycle; report it
            # when scheduling rather than failing halfway through init.
            self.add_dependency(prerequisite, dependent, validate_acyclic=False)

    # ------------------------------------------------------------------ #
    # Graph mutation
    # ------------------------------------------------------------------ #
    def add_job(self, job_id: JobId, priority: int = 0) -> None:
        """Add a job, or update its priority if it already exists."""
        if job_id not in self._graph:
            self._graph[job_id] = []
            self._indegree[job_id] = 0
            self._position[job_id] = self._next_position
            self._next_position += 1
        self._priorities[job_id] = priority

    def set_priority(self, job_id: JobId, priority: int) -> None:
        """Set priority for a job. Higher priority runs first when ready."""
        self._ensure_job(job_id)
        self._priorities[job_id] = priority

    def add_dependency(
        self,
        prerequisite: JobId,
        dependent: JobId,
        *,
        validate_acyclic: bool = True,
    ) -> None:
        """Add `prerequisite -> dependent`.

        With `validate_acyclic=True`, reject additions that would make future
        scheduling impossible. This is the dynamic-dependency follow-up: the
        indegree and adjacency maps are updated in O(1), while optional cycle
        validation checks whether `dependent` already reaches `prerequisite`.
        """
        self._ensure_job(prerequisite)
        self._ensure_job(dependent)

        edge = (prerequisite, dependent)
        if edge in self._edges:
            return
        if validate_acyclic and self.would_create_cycle(prerequisite, dependent):
            raise CycleError(
                f"adding dependency {prerequisite!r} -> {dependent!r} creates a cycle",
                remaining_jobs=(prerequisite, dependent),
            )

        self._edges.add(edge)
        self._graph[prerequisite].append(dependent)
        self._indegree[dependent] += 1

    def remove_dependency(self, prerequisite: JobId, dependent: JobId) -> bool:
        """Remove an edge if present; return whether anything changed."""
        edge = (prerequisite, dependent)
        if edge not in self._edges:
            return False

        self._edges.remove(edge)
        self._graph[prerequisite].remove(dependent)
        self._indegree[dependent] -= 1
        return True

    # ------------------------------------------------------------------ #
    # Scheduling / cycle detection
    # ------------------------------------------------------------------ #
    def execution_order(
        self,
        *,
        smallest_job_id_first: bool = False,
        use_priority: bool = False,
    ) -> list[JobId]:
        """Return a valid execution order.

        Modes:
            - default: FIFO order among currently ready jobs, via deque
            - smallest_job_id_first=True: min-heap by job id
            - use_priority=True: max-heap by priority; ties use insertion order,
              or job id when `smallest_job_id_first` is also true
        """
        indegree = dict(self._indegree)
        order: list[JobId] = []
        use_heap = smallest_job_id_first or use_priority

        ready_jobs = [job for job in self._graph if indegree[job] == 0]
        if use_heap:
            ready: list[tuple[Any, ...]] | deque[JobId] = []
            for job in ready_jobs:
                self._push_ready(
                    ready,
                    job,
                    use_priority=use_priority,
                    smallest_job_id_first=smallest_job_id_first,
                )
        else:
            ready = deque(ready_jobs)

        while ready:
            current = self._pop_ready(ready, use_heap=use_heap)
            order.append(current)

            for unlocked in self._graph[current]:
                indegree[unlocked] -= 1
                if indegree[unlocked] == 0:
                    self._push_ready(
                        ready,
                        unlocked,
                        use_priority=use_priority,
                        smallest_job_id_first=smallest_job_id_first,
                    )

        if len(order) != len(self._graph):
            remaining = [job for job in self._graph if indegree[job] > 0]
            raise CycleError("dependency graph contains a cycle", remaining)
        return order

    def has_cycle(self) -> bool:
        """Return True if no complete topological ordering exists."""
        try:
            self.execution_order()
        except CycleError:
            return True
        return False

    def would_create_cycle(self, prerequisite: JobId, dependent: JobId) -> bool:
        """Would adding `prerequisite -> dependent` introduce a cycle?"""
        edge = (prerequisite, dependent)
        if edge in self._edges:
            return False
        if prerequisite == dependent:
            return True
        if prerequisite not in self._graph or dependent not in self._graph:
            return False
        return self._path_exists(dependent, prerequisite)

    # ------------------------------------------------------------------ #
    # Read-only inspection helpers
    # ------------------------------------------------------------------ #
    @property
    def jobs(self) -> tuple[JobId, ...]:
        return tuple(self._graph)

    @property
    def dependencies(self) -> tuple[Dependency, ...]:
        return tuple(self._edges)

    @property
    def adjacency(self) -> dict[JobId, tuple[JobId, ...]]:
        return {job: tuple(children) for job, children in self._graph.items()}

    @property
    def indegree(self) -> dict[JobId, int]:
        return dict(self._indegree)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _ensure_job(self, job_id: JobId) -> None:
        if job_id not in self._graph:
            self.add_job(job_id)

    def _path_exists(self, start: JobId, target: JobId) -> bool:
        stack = [start]
        seen: set[JobId] = set()
        while stack:
            current = stack.pop()
            if current == target:
                return True
            if current in seen:
                continue
            seen.add(current)
            stack.extend(self._graph[current])
        return False

    def _heap_entry(
        self,
        job: JobId,
        *,
        use_priority: bool,
        smallest_job_id_first: bool,
    ) -> tuple[Any, ...]:
        priority_key = -self._priorities.get(job, 0) if use_priority else 0
        if smallest_job_id_first:
            return (priority_key, job, self._position[job], job)
        return (priority_key, self._position[job], job)

    def _push_ready(
        self,
        ready: list[tuple[Any, ...]] | deque[JobId],
        job: JobId,
        *,
        use_priority: bool,
        smallest_job_id_first: bool,
    ) -> None:
        if isinstance(ready, deque):
            ready.append(job)
            return
        try:
            heapq.heappush(
                ready,
                self._heap_entry(
                    job,
                    use_priority=use_priority,
                    smallest_job_id_first=smallest_job_id_first,
                ),
            )
        except TypeError as exc:
            raise TypeError(
                "smallest_job_id_first requires job ids with a consistent ordering"
            ) from exc

    @staticmethod
    def _pop_ready(
        ready: list[tuple[Any, ...]] | deque[JobId],
        *,
        use_heap: bool,
    ) -> JobId:
        if use_heap:
            return heapq.heappop(ready)[-1]
        return ready.popleft()


def determine_execution_order(
    jobs: Iterable[JobId],
    dependencies: Iterable[Dependency],
    *,
    priorities: Mapping[JobId, int] | None = None,
    smallest_job_id_first: bool = False,
    use_priority: bool | None = None,
) -> list[JobId]:
    """Functional wrapper for the common interview signature."""
    scheduler = JobDependencyScheduler(jobs, dependencies, priorities=priorities)
    return scheduler.execution_order(
        smallest_job_id_first=smallest_job_id_first,
        use_priority=bool(priorities) if use_priority is None else use_priority,
    )


if __name__ == "__main__":
    jobs = [1, 2, 3, 4, 5, 6]
    dependencies = [
        (1, 3),
        (2, 3),
        (3, 4),
        (3, 5),
        (5, 6),
    ]

    print("=== FIFO ready queue ===")
    scheduler = JobDependencyScheduler(jobs, dependencies)
    print(scheduler.execution_order())  # [1, 2, 3, 4, 5, 6]

    print("\n=== smallest ready job id first ===")
    print(scheduler.execution_order(smallest_job_id_first=True))

    print("\n=== high-priority ready jobs first ===")
    priorities = {4: 10, 5: 50}
    priority_scheduler = JobDependencyScheduler(jobs, dependencies, priorities)
    print(priority_scheduler.execution_order(use_priority=True))  # 5 before 4

    print("\n=== dynamic dependency addition ===")
    priority_scheduler.add_dependency(4, 6)
    print(priority_scheduler.execution_order(use_priority=True))

    print("\n=== cycle detection ===")
    try:
        priority_scheduler.add_dependency(6, 2)
    except CycleError as exc:
        print(exc)
