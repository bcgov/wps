"""
The SFMS raster graphs: every raster one cadence's run produces, the order the nodes run in, and
the inputs each node depends on.

A node declares its inputs by the step they come from:

- ``same_step_inputs``: written by an earlier node in the step being calculated, named as that
  node's outputs, so ISI reads ``ffmc.outputs(FFMC)``, the FFMC just calculated
- ``previous_step_inputs``: its own rasters at the cadence's previous step, so daily FFMC reads
  yesterday's FFMC and hourly FFMC the last hour's (``StepKeys.previous_step_key``)
- ``latest_daily_inputs``: outputs of a node of the daily graph, whatever the graph's cadence, so
  hourly FWI reads ``bui.outputs(BUI)``, today's daily BUI from 20:00 UTC and yesterday's before
  (``StepKeys.latest_daily_key``)

A node with none of these depends on no other node or step: it's made from station observations
and static rasters only. Previous step and latest daily inputs are the step's seeds. They're
actuals, or forecasts for a forecast past its first day (``StepKeys.for_run``). A node that reads
its previous value can instead be reset from station observations, when there's no previous value
or it needs correcting; it then has no previous step inputs.

Each node checks its own inputs: that they're inputs it can have (``Node.check_inputs``), and that
they exist before it runs (``Node.run``). It records the seeds it reads in the run's manifest, or
the seeds it's missing as the run's failure. A node whose inputs don't exist is skipped, and so
are the nodes that read it.

A graph is a definition with no time in it. ``raster_keys_for`` gives the keys a step at a given
time reads and writes, so a job can check what exists before running anything; ``execute`` runs
the step's nodes in order. Which steps to run is the job's: the hourly catch-up window, the
forecast days in order.
"""

import enum
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE, Cadence
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.danger_rating_step import interpolate_danger_rating
from wps_sfms.fbp_step import calculate_primary_fbp
from wps_sfms.fmc_step import calculate_fmc
from wps_sfms.interpolation.field import (
    ScalarField,
    build_dc_field,
    build_dmc_field,
    build_ffmc_field,
)
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWICalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
)
from wps_sfms.processors.idw import Interpolator
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.temporal_fuel_step import resolve_temporal_fuel
from wps_sfms.weather_step import interpolate_raster, interpolate_weather

logger = logging.getLogger(__name__)

# the step a run's missing seeds are recorded under in its manifest, named when only FWI had seeds
SEED_CHECK_STEP = "fwi_seed_check"


class DerivedRaster(enum.Enum):
    """Rasters derived from static rasters and stations: not weather, FWI or FBP parameters."""

    FMC = "fmc"
    TEMPORAL_FUEL = "temporal_fuel"
    DANGER_RATING = "danger_rating"


Raster = SFMSInterpolatedWeatherParameter | FWIParameter | FBPParameter | DerivedRaster

RasterKeys = Mapping[Raster, S3Key]
"""S3 key of each of a step's rasters."""


def _names(rasters: Iterable[Raster]) -> str:
    return ", ".join(raster.value for raster in rasters)


@dataclass(frozen=True)
class NodeInputs:
    """What a node is calculated from: the S3 keys of its inputs, by the step they're from."""

    context: SFMSRunContext
    cadence: Cadence
    station_weather: Sequence[SFMSStationWeather]
    """The step's station observations."""
    reset: bool
    """Whether a node reading its previous value is reset from ``station_weather`` instead."""
    same_step_keys: RasterKeys
    previous_step_keys: RasterKeys
    latest_daily_keys: RasterKeys

    def same_step(self, raster: Raster) -> S3Key:
        """The S3 key of a same step input, as an earlier node wrote it."""
        if raster not in self.same_step_keys:
            raise KeyError(
                f"{raster.value} isn't a same step input: "
                f"{_names(self.same_step_keys) or 'there are none'}"
            )
        return self.same_step_keys[raster]

    def previous_step(self, raster: Raster) -> S3Key:
        """The S3 key of a previous step input."""
        if raster not in self.previous_step_keys:
            reason = (
                "the node is reset from stations instead"
                if self.reset
                else _names(self.previous_step_keys) or "there are none"
            )
            raise KeyError(f"{raster.value} isn't a previous step input: {reason}")
        return self.previous_step_keys[raster]

    def latest_daily(self, raster: Raster) -> S3Key:
        """The S3 key of a latest daily input."""
        if raster not in self.latest_daily_keys:
            raise KeyError(
                f"{raster.value} isn't a latest daily input: "
                f"{_names(self.latest_daily_keys) or 'there are none'}"
            )
        return self.latest_daily_keys[raster]


@dataclass(frozen=True)
class StepRun:
    """The step of a run a graph is calculating, which each of its nodes runs in."""

    context: SFMSRunContext
    """The run, which tracks each node's jobs and records them in the run's manifest."""
    cadence: Cadence
    keys: "StepKeys"
    """The S3 keys of the step's seeds and outputs."""
    station_weather: Sequence[SFMSStationWeather]
    """The step's station observations."""
    reset: bool
    """Whether nodes reading their previous value are reset from ``station_weather`` instead."""


@dataclass(frozen=True)
class NodeResult:
    """What running a node did: the rasters it wrote, or why it was skipped."""

    outputs: RasterKeys
    """S3 key of each raster it wrote, none when it was skipped."""
    unproduced_inputs: tuple[Raster, ...] = ()
    """Same step inputs no earlier node produced."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each previous step or latest daily input that doesn't exist."""

    @property
    def skipped(self) -> bool:
        return bool(self.unproduced_inputs or self.missing_seeds)


@dataclass(frozen=True)
class NodeOutput:
    """A raster a node writes, as another node's input, e.g. ``weather.outputs(TEMP)``."""

    node: "Node"
    raster: Raster


# a node is compared by identity, so an input's node is that exact node, not one like it
@dataclass(frozen=True, kw_only=True, eq=False)
class Node(ABC):
    """One calculation of a run: the inputs it depends on, the rasters it writes, and how."""

    same_step_inputs: tuple[NodeOutput, ...] = ()
    """Outputs of earlier nodes in the step being calculated."""
    previous_step_inputs: tuple[Raster, ...] = ()
    """Its own rasters at the previous step."""
    latest_daily_inputs: tuple[NodeOutput, ...] = ()
    """Outputs of daily graph nodes at the latest daily step, for a raster only it produces."""

    def outputs(self, *rasters: Raster) -> tuple[NodeOutput, ...]:
        """``rasters`` it writes, as another node's inputs."""
        for raster in rasters:
            if raster not in self.writes:
                raise ValueError(f"{self.name} doesn't write {raster.value}")
        return tuple(NodeOutput(self, raster) for raster in rasters)

    @property
    def same_step_rasters(self) -> tuple[Raster, ...]:
        return tuple(node_output.raster for node_output in self.same_step_inputs)

    @property
    def latest_daily_rasters(self) -> tuple[Raster, ...]:
        return tuple(node_output.raster for node_output in self.latest_daily_inputs)

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def writes(self) -> tuple[Raster, ...]: ...

    @property
    @abstractmethod
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        """Every job the node is tracked as."""

    async def run(self, step: StepRun, produced: RasterKeys) -> NodeResult:
        """
        Calculate the node if its inputs exist, recording the seeds it reads in the run's
        manifest, or skip it, recording any missing seeds as the run's failure.

        :param step: The step it's run in
        :param produced: The rasters the step's earlier nodes produced
        :return: The rasters it wrote, or why it was skipped
        """
        unproduced = self.unproduced_inputs(produced)
        if unproduced:
            logger.warning("Skipping %s: %s wasn't produced", self.name, _names(unproduced))
            return NodeResult({}, unproduced_inputs=tuple(unproduced))

        missing_seeds = await self.missing_seeds(step.keys, step.context.s3_client, step.reset)
        if missing_seeds:
            self._record_missing_seeds(step, missing_seeds)
            return NodeResult({}, missing_seeds=tuple(missing_seeds))

        inputs = NodeInputs(
            step.context,
            step.cadence,
            step.station_weather,
            step.reset,
            same_step_keys={raster: produced[raster] for raster in self.same_step_rasters},
            previous_step_keys={
                raster: step.keys.previous_step_key(raster)
                for raster in self.previous_step_inputs_for(step.reset)
            },
            latest_daily_keys={
                raster: step.keys.latest_daily_key(raster) for raster in self.latest_daily_rasters
            },
        )
        step.context.manifest.record_seed_rasters(
            {**inputs.previous_step_keys, **inputs.latest_daily_keys}
        )
        return NodeResult(await self.calculate(inputs))

    def _record_missing_seeds(self, step: StepRun, missing_seeds: Sequence[str]) -> None:
        """Record missing seeds as the run's failure, so it isn't reported a success."""
        context = step.context
        message = (
            f"Missing {step.keys.seed_run_type.value} seed rasters for {self.name} in the "
            f"{step.cadence.name} run at {context.datetime_to_process.isoformat()}: "
            f"{', '.join(missing_seeds)}"
        )
        # the first failure is kept, so a node that failed earlier stays the run's failed step
        context.manifest.record_failure(SEED_CHECK_STEP, RuntimeError(message))
        logger.warning("Skipping %s: %s", self.name, message)

    @abstractmethod
    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        """Produce the node's rasters, returning the S3 key of each it wrote."""

    @property
    def resets_from_stations(self) -> bool:
        """Whether it can be calculated from station observations instead of its previous value."""
        return False

    def previous_step_inputs_for(self, reset: bool) -> tuple[Raster, ...]:
        """Its previous step inputs, none when it's reset from stations instead."""
        return () if reset and self.resets_from_stations else self.previous_step_inputs

    def check_inputs(self) -> None:
        """
        Check its inputs are ones it can have. It reads only its own rasters from the previous
        step, and reads its previous value exactly when it can be reset from stations instead,
        for when there's none.
        """
        previous_step_others = [
            raster for raster in self.previous_step_inputs if raster not in self.writes
        ]
        if previous_step_others:
            raise ValueError(
                f"{self.name} can only read its own previous value, not "
                f"{_names(previous_step_others)}"
            )
        if self.previous_step_inputs and not self.resets_from_stations:
            raise ValueError(f"{self.name} reads its previous value but has no station reset")
        if self.resets_from_stations and not self.previous_step_inputs:
            raise ValueError(f"{self.name} has a station reset but doesn't read its previous value")

    def unproduced_inputs(self, produced: RasterKeys) -> list[Raster]:
        """Its same step inputs that no earlier node of the step produced."""
        return [raster for raster in self.same_step_rasters if raster not in produced]

    async def missing_seeds(
        self, step_keys: "StepKeys", s3_client: S3Client, reset: bool
    ) -> list[str]:
        """
        Its previous step and latest daily inputs that don't exist.

        :return: ``raster=key`` of each missing seed
        """
        seed_keys = {
            raster: step_keys.previous_step_key(raster)
            for raster in self.previous_step_inputs_for(reset)
        } | {raster: step_keys.latest_daily_key(raster) for raster in self.latest_daily_rasters}
        return [
            f"{raster.value}={key}"
            for raster, key in seed_keys.items()
            if not await s3_client.all_objects_exist(key)
        ]


@dataclass(frozen=True)
class GraphResult:
    """What a step of a graph produced, and why anything wasn't."""

    outputs: RasterKeys
    """S3 key of every raster the step produced or was given."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each seed that didn't exist."""
    skipped: tuple[str, ...] = ()
    """Names of the nodes that didn't run because an input didn't exist."""

    def outputs_of[R: Raster](self, kind: type[R]) -> dict[R, S3Key]:
        """The step's outputs of one kind, e.g. its FWI indices."""
        return {raster: key for raster, key in self.outputs.items() if isinstance(raster, kind)}


@dataclass(frozen=True)
class StepKeys:
    """
    The S3 keys of the rasters one step of a graph reads from other steps (its seeds) and writes.
    Building it doesn't calculate anything, so jobs use it to check what exists before starting
    a run, e.g. which hours are already complete, or whether the daily BUI is there yet.
    """

    graph: "RasterGraph"
    target_datetime: datetime
    """UTC datetime of the step."""
    run_type: RunType
    """Run type of the rasters the step writes."""
    raster_addresser: SFMSNGRasterAddresser
    seed_run_type: RunType
    """Run type of its seeds: a forecast's first day reads actuals."""

    @classmethod
    def for_run(cls, graph: "RasterGraph", context: SFMSRunContext) -> "StepKeys":
        """
        The keys a run's step of ``graph`` reads and writes. Its seeds are actuals when the
        previous step falls on the run's ``seed_actual_date``, and forecasts otherwise: an actual
        run and the first forecast date start from actuals, later forecast dates from the
        forecast before them.
        """
        target_datetime = context.datetime_to_process
        previous_datetime = graph.cadence.previous(target_datetime)
        seed_run_type = (
            RunType.ACTUAL
            if previous_datetime.date() == context.seed_actual_date
            else RunType.FORECAST
        )
        return cls(
            graph, target_datetime, context.run_type, context.raster_addresser, seed_run_type
        )

    def previous_step_key(self, raster: Raster) -> S3Key:
        """
        The key of ``raster`` at the graph cadence's previous step: yesterday's for the daily
        graph, the last hour's for the hourly graph.
        """
        previous = self.graph.cadence.previous(self.target_datetime)
        return self.raster_addresser.get_raster_key(
            previous, self.seed_run_type, raster.value, self.graph.cadence
        )

    def latest_daily_key(self, raster: Raster) -> S3Key:
        """
        The key of the latest daily ``raster`` at the step, whatever the graph's cadence:
        today's from 20:00 UTC, yesterday's before.
        """
        latest_daily = DAILY_CADENCE.step_at(self.target_datetime)
        return self.raster_addresser.get_raster_key(
            latest_daily, self.seed_run_type, raster.value, DAILY_CADENCE
        )

    def previous_step_keys(self) -> dict[Raster, S3Key]:
        """The keys of every node's previous step inputs."""
        return {
            raster: self.previous_step_key(raster) for raster in self.graph.previous_step_inputs
        }

    def latest_daily_keys(self) -> dict[Raster, S3Key]:
        """The keys of every node's latest daily inputs, e.g. the daily BUI hourly FWI reads."""
        return {raster: self.latest_daily_key(raster) for raster in self.graph.latest_daily_inputs}

    def seed_keys(self) -> dict[Raster, S3Key]:
        """The keys of every node's seeds: its previous step and latest daily inputs."""
        return self.previous_step_keys() | self.latest_daily_keys()

    async def missing_seeds(self, s3_client: S3Client) -> list[str]:
        """
        The seeds that don't exist.

        :param s3_client: Client the seeds are looked up with
        :return: ``raster=key`` for each missing seed, empty when all exist
        """
        return [
            f"{raster.value}={key}"
            for raster, key in self.seed_keys().items()
            if not await s3_client.all_objects_exist(key)
        ]

    def output_key(self, raster: Raster) -> S3Key:
        """The key the step writes ``raster`` to."""
        return self.raster_addresser.get_raster_key(
            self.target_datetime, self.run_type, raster.value, self.graph.cadence
        )

    def output_keys(self, rasters: Iterable[Raster]) -> dict[Raster, S3Key]:
        """The keys the step writes ``rasters`` to, e.g. ``graph.writes_of(FWIParameter)``."""
        return {raster: self.output_key(raster) for raster in rasters}

    async def is_complete(self, s3_client: S3Client, rasters: Iterable[Raster]) -> bool:
        """Whether every one of ``rasters`` the step writes exists."""
        return await s3_client.all_objects_exist(*self.output_keys(rasters).values())


@dataclass(frozen=True)
class RasterGraph:
    """The nodes one cadence's run produces, in the order they run."""

    cadence: Cadence
    nodes: tuple[Node, ...]
    daily: "RasterGraph | None" = None
    """The daily graph, for a graph with latest daily inputs."""

    def __post_init__(self):
        for node in self.nodes:
            node.check_inputs()
        self._check_unique_names()
        self._check_one_writer_per_raster()
        self._check_same_step_inputs_are_from_earlier_nodes()
        self._check_latest_daily_inputs_are_from_the_daily_graph()

    def _check_unique_names(self):
        names = [node.name for node in self.nodes]
        if len(set(names)) != len(names):
            raise ValueError(f"Each node needs a unique name: {names}")
        job_names = [job_name for node in self.nodes for job_name in node.job_names]
        if len(set(job_names)) != len(job_names):
            raise ValueError(f"Each job is tracked by one node: {[j.value for j in job_names]}")

    def _check_one_writer_per_raster(self):
        written = [raster for node in self.nodes for raster in node.writes]
        if len(set(written)) != len(written):
            raise ValueError(f"Each raster needs exactly one node: {_names(written)}")

    def _check_same_step_inputs_are_from_earlier_nodes(self):
        """The nodes run in the order listed, so each same step input is of an earlier node."""
        for position, node in enumerate(self.nodes):
            earlier_nodes = self.nodes[:position]
            for node_output in node.same_step_inputs:
                if node_output.node not in earlier_nodes:
                    raise ValueError(
                        f"{node.name} reads {node_output.raster.value} from "
                        f"{node_output.node.name}, which isn't listed before it"
                    )

    def _check_latest_daily_inputs_are_from_the_daily_graph(self):
        daily_nodes = self.daily.nodes if self.daily else ()
        for node in self.nodes:
            for node_output in node.latest_daily_inputs:
                if node_output.node not in daily_nodes:
                    raise ValueError(
                        f"{node.name} reads the latest daily {node_output.raster.value} from "
                        f"{node_output.node.name}, which isn't in the daily graph"
                    )

    def node(self, name: str) -> Node:
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(name)

    def writes_of[R: Raster](self, kind: type[R]) -> tuple[R, ...]:
        """The rasters of one kind the graph writes, e.g. its FWI indices."""
        return tuple(
            raster for node in self.nodes for raster in node.writes if isinstance(raster, kind)
        )

    @property
    def previous_step_inputs(self) -> tuple[Raster, ...]:
        """Every node's previous step inputs, e.g. the daily FFMC, DMC and DC."""
        return tuple(raster for node in self.nodes for raster in node.previous_step_inputs)

    @property
    def latest_daily_inputs(self) -> tuple[Raster, ...]:
        """Every node's latest daily inputs, e.g. the daily BUI hourly FWI reads."""
        return tuple(
            dict.fromkeys(raster for node in self.nodes for raster in node.latest_daily_rasters)
        )

    def raster_keys_for(
        self,
        target_datetime: datetime,
        run_type: RunType,
        raster_addresser: SFMSNGRasterAddresser,
        seed_run_type: RunType | None = None,
    ) -> StepKeys:
        """
        The keys of the rasters this graph reads from other steps (seeds) and writes for one step
        at ``target_datetime``. Building it doesn't calculate anything, so jobs use it to check
        what exists before starting a run.

        :param target_datetime: UTC datetime of the step
        :param run_type: Run type of the rasters the step writes
        :param raster_addresser: Addresser naming the step's keys
        :param seed_run_type: Run type of the seeds, when not ``run_type``
        :return: The step's raster keys
        """
        return StepKeys(
            self, target_datetime, run_type, raster_addresser, seed_run_type or run_type
        )

    async def execute(
        self,
        context: SFMSRunContext,
        station_weather: Sequence[SFMSStationWeather],
        *,
        reset: bool = False,
        provided: RasterKeys | None = None,
    ) -> GraphResult:
        """
        Run the run's step of the graph: each node in order whose inputs exist.

        :param context: The run, which sets when the step is, tracks each node's jobs and
            records them in the run's manifest
        :param station_weather: The step's station observations
        :param reset: Reset the nodes that read their previous value from ``station_weather``
            instead. Daily runs reset FFMC, DMC and DC on April and May Mondays; hourly runs reset
            FFMC when there's no previous hour to calculate forward from.
        :param provided: Rasters of this step that already exist, so the nodes that write them
            aren't run, e.g. an hour's weather from an earlier run
        :return: The step's outputs, and what was skipped
        """
        step = StepRun(
            context, self.cadence, StepKeys.for_run(self, context), station_weather, reset
        )
        outputs: dict[Raster, S3Key] = dict(provided or {})
        missing_seeds: list[str] = []
        skipped: list[str] = []

        for node in self.nodes:
            if all(raster in outputs for raster in node.writes):
                logger.info("Skipping %s: its rasters already exist", node.name)
                continue
            result = await node.run(step, outputs)
            if result.skipped:
                skipped.append(node.name)
                missing_seeds += result.missing_seeds
            outputs.update(result.outputs)

        return GraphResult(outputs, missing_seeds=tuple(missing_seeds), skipped=tuple(skipped))


# the nodes


@dataclass(frozen=True)
class StationReset:
    """How an FWI code is interpolated from station observations, instead of calculated forward."""

    job_name: SFMSRunLogJobName
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField]


@dataclass(frozen=True, kw_only=True, eq=False)
class FWIEquation(Node):
    """
    An FWI index, calculated by its equation from its inputs. FFMC, DMC and DC, which read their
    own previous value, are interpolated from station observations instead on a reset.
    """

    calculator: FWICalculator
    job_name: SFMSRunLogJobName
    """Job the calculation is tracked as."""
    station_reset: StationReset | None = None
    """How it's interpolated from stations on a reset."""

    @property
    def fwi_param(self) -> FWIParameter:
        return self.calculator.fwi_param

    @property
    def name(self) -> str:
        return self.fwi_param.value

    @property
    def writes(self) -> tuple[Raster, ...]:
        return (self.fwi_param,)

    @property
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        if self.station_reset is None:
            return (self.job_name,)
        return (self.job_name, self.station_reset.job_name)

    @property
    def resets_from_stations(self) -> bool:
        return self.station_reset is not None

    def check_inputs(self) -> None:
        """Also check its inputs are its equation's, from the steps its equation reads them."""
        super().check_inputs()
        if set(self.previous_step_inputs) != set(self.calculator.previous_step_inputs):
            raise ValueError(
                f"{self.name}'s previous step inputs are {_names(self.previous_step_inputs)}, not "
                f"its equation's: {_names(self.calculator.previous_step_inputs)}"
            )
        declared_inputs = set(self.same_step_rasters) | set(self.latest_daily_rasters)
        if declared_inputs != set(self.calculator.inputs):
            raise ValueError(
                f"{self.name}'s same step and latest daily inputs are "
                f"{_names(declared_inputs)}, not its equation's: {_names(self.calculator.inputs)}"
            )

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        if inputs.reset and self.station_reset is not None:
            return await self._interpolate_from_stations(inputs)
        return await self._calculate_forward(inputs)

    async def _calculate_forward(self, inputs: NodeInputs) -> RasterKeys:
        context = inputs.context
        weather_keys = {
            raster: inputs.same_step(raster)
            for raster in self.same_step_rasters
            if isinstance(raster, SFMSInterpolatedWeatherParameter)
        }
        index_keys = {
            **{
                raster: inputs.same_step(raster)
                for raster in self.same_step_rasters
                if isinstance(raster, FWIParameter)
            },
            **{raster: inputs.previous_step(raster) for raster in self.previous_step_inputs},
            **{raster: inputs.latest_daily(raster) for raster in self.latest_daily_rasters},
        }

        async def _calculate() -> FWIInputs:
            fwi_inputs = context.raster_addresser.get_fwi_inputs(
                context.datetime_to_process,
                self.fwi_param,
                context.run_type,
                weather_keys,
                index_keys,
                inputs.cadence,
            )
            await FWIProcessor(context.datetime_to_process).calculate_index(
                context.s3_client, multi_wps_dataset_context, self.calculator, fwi_inputs
            )
            return fwi_inputs

        fwi_inputs = await context.track(self.job_name, _calculate)
        context.manifest.record_raster_output(self.fwi_param, fwi_inputs.output_key)
        return {self.fwi_param: fwi_inputs.output_key}

    async def _interpolate_from_stations(self, inputs: NodeInputs) -> RasterKeys:
        context = inputs.context
        logger.info(
            "Interpolating %s %s from station observations for %s",
            inputs.cadence.name,
            self.name,
            context.datetime_to_process.isoformat(),
        )
        mask_path = context.raster_addresser.get_mask_key()
        context.manifest.record_static_rasters({"mask": mask_path})
        output_key = context.raster_addresser.get_index_key(
            context.datetime_to_process, self.fwi_param, context.run_type, inputs.cadence
        )
        key = await interpolate_raster(
            context,
            self.station_reset.job_name,
            self.fwi_param,
            output_key,
            Interpolator(mask_path, self.station_reset.build_field(inputs.station_weather)),
        )
        return {self.fwi_param: key}


@dataclass(frozen=True, kw_only=True, eq=False)
class Weather(Node):
    """Weather interpolated from station observations, at the graph's cadence."""

    interpolation_jobs: tuple[SFMSRunLogJobName, ...]
    """The job each weather parameter's interpolation is tracked as."""
    name = "weather"
    writes = tuple(SFMSInterpolatedWeatherParameter)

    @property
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        return self.interpolation_jobs

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        return await interpolate_weather(inputs.context, inputs.station_weather, inputs.cadence)


class FoliarMoistureContent(Node):
    """Foliar moisture content, from static rasters on the base fuel grid."""

    name = "fmc"
    writes = (DerivedRaster.FMC,)
    job_names = (SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,)

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        return {DerivedRaster.FMC: await calculate_fmc(inputs.context)}


class DangerRating(Node):
    """Danger rating interpolated from the stations that have one."""

    name = "danger_rating"
    writes = (DerivedRaster.DANGER_RATING,)
    job_names = (SFMSRunLogJobName.DANGER_RATING_INTERPOLATION,)

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        key = await interpolate_danger_rating(inputs.context, inputs.station_weather)
        # None when no station has a danger rating, which the step has already reported
        return {} if key is None else {DerivedRaster.DANGER_RATING: key}


class TemporalFuel(Node):
    """The date's fuel types, with grass and deciduous fuels set by green-up and curing."""

    name = "temporal_fuel"
    writes = (DerivedRaster.TEMPORAL_FUEL,)
    job_names = (SFMSRunLogJobName.TEMPORAL_FUEL,)

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        return {DerivedRaster.TEMPORAL_FUEL: await resolve_temporal_fuel(inputs.context)}


class PrimaryFBP(Node):
    """Primary fire behaviour on the date's temporal fuel."""

    name = "primary_fbp"
    writes = tuple(FBPParameter)
    job_names = (SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,)

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        wind = (
            SFMSInterpolatedWeatherParameter.WIND_SPEED,
            SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
        )
        return await calculate_primary_fbp(
            inputs.context,
            inputs.same_step(DerivedRaster.TEMPORAL_FUEL),
            inputs.same_step(DerivedRaster.FMC),
            {raster: inputs.same_step(raster) for raster in wind},
            {raster: inputs.same_step(raster) for raster in (FWIParameter.FFMC, FWIParameter.BUI)},
        )


# the graphs

TEMP = SFMSInterpolatedWeatherParameter.TEMP
RH = SFMSInterpolatedWeatherParameter.RH
WIND_SPEED = SFMSInterpolatedWeatherParameter.WIND_SPEED
WIND_DIRECTION = SFMSInterpolatedWeatherParameter.WIND_DIRECTION
PRECIP = SFMSInterpolatedWeatherParameter.PRECIP
FFMC = FWIParameter.FFMC
DMC = FWIParameter.DMC
DC = FWIParameter.DC
ISI = FWIParameter.ISI
BUI = FWIParameter.BUI
FMC = DerivedRaster.FMC
TEMPORAL_FUEL = DerivedRaster.TEMPORAL_FUEL

# the daily graph's nodes

# no inputs: made from static rasters only
fmc = FoliarMoistureContent()
# no inputs: interpolated from the day's station observations
weather = Weather(
    interpolation_jobs=(
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.RH_INTERPOLATION,
        SFMSRunLogJobName.WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
    )
)
# no inputs: interpolated from the day's station observations
danger_rating = DangerRating()
ffmc = FWIEquation(
    calculator=FFMCCalculator(),
    job_name=SFMSRunLogJobName.FFMC_CALCULATION,
    previous_step_inputs=(FFMC,),
    same_step_inputs=weather.outputs(TEMP, RH, WIND_SPEED, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field),
)
dmc = FWIEquation(
    calculator=DMCCalculator(),
    job_name=SFMSRunLogJobName.DMC_CALCULATION,
    previous_step_inputs=(DMC,),
    same_step_inputs=weather.outputs(TEMP, RH, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_dmc_field),
)
dc = FWIEquation(
    calculator=DCCalculator(),
    job_name=SFMSRunLogJobName.DC_CALCULATION,
    previous_step_inputs=(DC,),
    same_step_inputs=weather.outputs(TEMP, RH, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.DC_INTERPOLATION, build_dc_field),
)
isi = FWIEquation(
    calculator=ISICalculator(),
    job_name=SFMSRunLogJobName.ISI_CALCULATION,
    same_step_inputs=(*ffmc.outputs(FFMC), *weather.outputs(WIND_SPEED)),
)
bui = FWIEquation(
    calculator=BUICalculator(),
    job_name=SFMSRunLogJobName.BUI_CALCULATION,
    same_step_inputs=(*dmc.outputs(DMC), *dc.outputs(DC)),
)
fwi = FWIEquation(
    calculator=FWIFinalCalculator(),
    job_name=SFMSRunLogJobName.FWI_CALCULATION,
    same_step_inputs=(*isi.outputs(ISI), *bui.outputs(BUI)),
)
# no inputs: made from static rasters only
temporal_fuel = TemporalFuel()
primary_fbp = PrimaryFBP(
    same_step_inputs=(
        *temporal_fuel.outputs(TEMPORAL_FUEL),
        *fmc.outputs(FMC),
        *ffmc.outputs(FFMC),
        *bui.outputs(BUI),
        *weather.outputs(WIND_SPEED, WIND_DIRECTION),
    )
)

DAILY_GRAPH = RasterGraph(
    DAILY_CADENCE,
    (fmc, weather, danger_rating, ffmc, dmc, dc, isi, bui, fwi, temporal_fuel, primary_fbp),
)

# the hourly graph's nodes

# no inputs: interpolated from the hour's station observations
hourly_weather = Weather(
    interpolation_jobs=(
        SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
    )
)
hourly_ffmc = FWIEquation(
    calculator=HourlyFFMCCalculator(),
    job_name=SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
    previous_step_inputs=(FFMC,),
    same_step_inputs=hourly_weather.outputs(TEMP, RH, WIND_SPEED, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION, build_ffmc_field),
)
hourly_isi = FWIEquation(
    calculator=ISICalculator(),
    job_name=SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
    same_step_inputs=(*hourly_ffmc.outputs(FFMC), *hourly_weather.outputs(WIND_SPEED)),
)
# there's no hourly BUI, so FWI reads the latest daily one
hourly_fwi = FWIEquation(
    calculator=FWIFinalCalculator(),
    job_name=SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    same_step_inputs=hourly_isi.outputs(ISI),
    latest_daily_inputs=bui.outputs(BUI),
)

HOURLY_GRAPH = RasterGraph(
    HOURLY_CADENCE, (hourly_weather, hourly_ffmc, hourly_isi, hourly_fwi), daily=DAILY_GRAPH
)
