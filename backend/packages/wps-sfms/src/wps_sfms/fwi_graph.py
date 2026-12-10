"""
The FWI graphs: the FWI equations each cadence calculates, each output feeding the inputs that
read it.

An input is fed from one of three places:

- the same step, when an equation in the graph calculates it: ISI reads this step's FFMC
- the previous step, when an equation reads its own output: FFMC reads the last FFMC
- the daily graph, for an input only it calculates: hourly FWI reads the daily BUI in effect

The equations run in the order they're listed, each after the ones it reads. The inputs fed
from the previous step or from the daily graph are the step's seeds (``StepRasterKeys``). An
index fed from its own previous value can instead be reset from station observations, when
there's no previous value or it needs correcting.

A graph is a definition with no time in it. ``raster_keys_for`` gives the keys a step at a
given time reads and writes, so a job can check what exists before running anything;
``execute`` calculates the run's step. Which steps to run is the job's: the hourly catch-up
window, the forecast days in order.
"""

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE, Cadence
from wps_shared.sfms.raster_addresser import FWIParameter, S3Key
from wps_shared.utils.s3_client import S3Client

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
from wps_sfms.run_context import FWIKeys, SFMSRunContext, WeatherKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.weather_step import interpolate_raster

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StationReset:
    """How an index is reset from station observations, instead of calculated forward."""

    job_name: SFMSRunLogJobName
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField]


@dataclass(frozen=True)
class FWINode:
    """One equation in an FWI graph, and the job it's tracked as."""

    equation: FWICalculator
    job_name: SFMSRunLogJobName
    reset: StationReset | None = None
    """How the index is reset from stations: needed when it's calculated from its own previous
    value."""

    @property
    def fwi_param(self) -> FWIParameter:
        return self.equation.fwi_param

    @property
    def reads_previous_value(self) -> bool:
        """Whether the equation reads its own value at the previous step."""
        return self.fwi_param in self.equation.previous_step_inputs


@dataclass(frozen=True)
class StepRasterKeys:
    """
    The keys of the rasters one step of a graph reads (its seeds) and writes (its outputs).
    Building it doesn't calculate anything, so jobs use it to check what exists before starting
    a run, e.g. which hours are already complete, or whether the daily BUI is there yet.
    """

    graph: "FWIGraph"
    target_datetime: datetime
    """UTC datetime of the step."""
    run_type: RunType
    """Run type of the rasters the step writes."""
    raster_addresser: SFMSNGRasterAddresser
    seed_run_type: RunType | None = None
    """Run type of what it reads, if not ``run_type``: a forecast's first day reads actuals."""

    def __post_init__(self):
        if self.seed_run_type is None:
            object.__setattr__(self, "seed_run_type", self.run_type)

    @classmethod
    def for_run(cls, graph: "FWIGraph", context: SFMSRunContext) -> "StepRasterKeys":
        """
        The keys of the rasters a run's step of ``graph`` reads and writes. It reads actuals when
        the previous step falls on the run's ``seed_actual_date``, and forecasts otherwise: an
        actual run and the first forecast date start from actuals, later forecast dates from the
        forecast before them.
        """
        target_datetime = context.datetime_to_process
        previous_step = graph.cadence.previous(target_datetime)
        seed_run_type = (
            RunType.ACTUAL if previous_step.date() == context.seed_actual_date else RunType.FORECAST
        )
        return cls(
            graph, target_datetime, context.run_type, context.raster_addresser, seed_run_type
        )

    def seed_keys(self, params: Iterable[FWIParameter] | None = None) -> FWIKeys:
        """
        The keys of the rasters the step reads: each of the graph's ``previous_value_indices`` at
        the previous step, and each of its ``daily_seeds`` at the daily step in effect. An hour
        reads today's daily BUI from 20:00 UTC, and yesterday's before.

        :param params: Only these seeds, e.g. ``graph.daily_seeds``, or all of them when None
        :return: Key of each seed raster
        """
        # previous hour's FFMC, or previous day's FFMC, DMC and DC
        keys = {param: self.previous_key(param) for param in self.graph.previous_value_indices}

        # hourly FWI uses today's daily BUI from 20:00 UTC, otherwise yesterday's
        keys.update({param: self.daily_key(param) for param in self.graph.daily_seeds})
        if params is None:
            return keys
        return {param: key for param, key in keys.items() if param in params}

    def previous_key(self, param: FWIParameter) -> S3Key:
        """The key of ``param`` at the previous step: the hour before, or the day before."""
        previous_step = self.graph.cadence.previous(self.target_datetime)
        return self.raster_addresser.get_index_key(
            previous_step, param, self.seed_run_type, self.graph.cadence
        )

    def daily_key(self, param: FWIParameter) -> S3Key:
        """The latest daily ``param``: today's from 20:00 UTC, else yesterday's."""
        daily_step = DAILY_CADENCE.step_at(self.target_datetime)
        return self.raster_addresser.get_index_key(
            daily_step, param, self.seed_run_type, DAILY_CADENCE
        )

    def output_key(self, param: FWIParameter) -> S3Key:
        """The key the step writes ``param`` to."""
        return self.raster_addresser.get_index_key(
            self.target_datetime, param, self.run_type, self.graph.cadence
        )

    async def missing_seeds(
        self, s3_client: S3Client, params: Iterable[FWIParameter] | None = None
    ) -> list[str]:
        """
        The seeds that don't exist.

        :param s3_client: Client the seeds are looked up with
        :param params: Only these seeds, or all of them when None
        :return: ``param=key`` for each missing seed, empty when all exist
        """
        return [
            f"{param.value}={key}"
            for param, key in self.seed_keys(params).items()
            if not await s3_client.all_objects_exist(key)
        ]

    def output_keys(self) -> FWIKeys:
        """The keys of the rasters the step writes: one per index the graph calculates."""
        return {node.fwi_param: self.output_key(node.fwi_param) for node in self.graph.nodes}

    async def is_complete(self, s3_client: S3Client) -> bool:
        """Whether every raster the step writes exists."""
        return await s3_client.all_objects_exist(*self.output_keys().values())


@dataclass(frozen=True)
class FWIGraph:
    """
    The FWI equations one cadence calculates, in the order they run, and where their other inputs
    come from.
    """

    cadence: Cadence
    nodes: tuple[FWINode, ...]
    daily_seeds: tuple[FWIParameter, ...] = ()
    """
    Indices this graph needs but doesn't calculate, read from the daily rasters instead. Hourly FWI
    needs BUI, so each hour reads the latest daily BUI: today's from 20:00 UTC, yesterday's before.
    """

    def __post_init__(self):
        self._check_one_equation_per_index()
        self._check_previous_step_inputs()
        self._check_order()
        self._check_daily_seeds_are_read()

    def _check_one_equation_per_index(self):
        outputs = [node.fwi_param for node in self.nodes]
        if len(set(outputs)) != len(outputs):
            raise ValueError(f"Each index needs exactly one equation: {outputs}")

    def _check_previous_step_inputs(self):
        """
        An equation can only read the previous value of the index it calculates (FFMC reads the
        previous FFMC), and has a station reset exactly when it does, for when there's no
        previous value.
        """
        for node in self.nodes:
            output_index = node.fwi_param
            other_previous_indices = [
                param for param in node.equation.previous_step_inputs if param != output_index
            ]
            if other_previous_indices:
                raise ValueError(
                    f"{output_index.value} can only read its own previous value, not "
                    f"{', '.join(param.value for param in other_previous_indices)}"
                )
            if node.reads_previous_value and node.reset is None:
                raise ValueError(
                    f"{output_index.value} reads its previous value but has no station reset"
                )
            if node.reset is not None and not node.reads_previous_value:
                raise ValueError(
                    f"{output_index.value} has a station reset but doesn't read its previous value"
                )

    def _check_order(self):
        """
        The nodes run in the order listed, so each same-step index input must be a daily seed or
        calculated by an earlier node. Previous step inputs are seeds, so they don't need checking.
        """
        for position, node in enumerate(self.nodes):
            calculated_earlier = {earlier.fwi_param for earlier in self.nodes[:position]}
            for input_index in node.equation.inputs:
                if not isinstance(input_index, FWIParameter):
                    # weather, interpolated before the step
                    continue
                if input_index in self.daily_seeds:
                    # read from the daily rasters, such as the daily BUI
                    continue
                if input_index not in calculated_earlier:
                    raise ValueError(
                        f"{node.fwi_param.value} reads {input_index.value} before it's "
                        "calculated: list it after the node that calculates it, or declare it as "
                        "a daily seed"
                    )

    def _check_daily_seeds_are_read(self):
        read = {param for node in self.nodes for param in node.equation.required_index_params}
        unread = set(self.daily_seeds) - read
        if unread:
            raise ValueError(
                f"No equation reads daily seeds {sorted(param.value for param in unread)}"
            )

    @property
    def previous_value_indices(self) -> tuple[FWIParameter, ...]:
        """Indices whose equation reads their own value at the previous step."""
        return tuple(node.fwi_param for node in self.nodes if node.reads_previous_value)

    def raster_keys_for(
        self,
        target_datetime: datetime,
        run_type: RunType,
        raster_addresser: SFMSNGRasterAddresser,
        seed_run_type: RunType | None = None,
    ) -> StepRasterKeys:
        """
        The keys of the rasters this graph reads (seeds) and writes (outputs) for one step at
        ``target_datetime``. Building it doesn't calculate anything, so jobs use it to check what
        exists before starting a run, e.g. which hours are already complete, or whether the daily
        BUI is there yet.

        :param target_datetime: UTC datetime of the step
        :param run_type: Run type of the rasters the step writes
        :param raster_addresser: Addresser naming the step's keys
        :param seed_run_type: Run type of the rasters it reads, when not ``run_type``
        :return: The step's raster keys
        """
        return StepRasterKeys(self, target_datetime, run_type, raster_addresser, seed_run_type)

    async def execute(
        self,
        context: SFMSRunContext,
        weather_keys: WeatherKeys,
        reset_observations: Sequence[SFMSStationWeather] | None = None,
    ) -> FWIKeys | None:
        """
        Calculate the run's step of the graph: forward from its seeds, or, given
        ``reset_observations``, interpolating the ``previous_value_indices`` from those station
        observations and calculating the rest. Daily runs reset FFMC, DMC and DC on April and May
        Mondays; hourly runs reset FFMC when there's no previous hour to calculate forward from.

        :param context: The run calculating the step, which sets when it is, tracks each index as
            a job and records it in the run's manifest
        :param weather_keys: The step's weather rasters
        :param reset_observations: The step's station observations, to reset the
            ``previous_value_indices`` from
        :return: Keys of the graph's index rasters, or None when seeds are missing
        """
        step_keys = StepRasterKeys.for_run(self, context)
        reset = reset_observations is not None
        # reset values replace the previous ones, so only the daily seeds are read
        seeds = self.daily_seeds if reset else self.previous_value_indices + self.daily_seeds
        if not await self._seeds_exist(context, step_keys, seeds):
            return None

        if reset:
            output_keys = await self._interpolate_from_stations(
                context, step_keys, reset_observations
            )
        else:
            logger.info(
                "Calculating %s %s FWI from existing rasters for %s",
                context.run_type.value,
                self.cadence.name,
                context.datetime_to_process.isoformat(),
            )
            output_keys: FWIKeys = {}
        for node in self.nodes:
            if node.fwi_param in output_keys:
                # interpolated from station observations instead
                continue
            input_keys = self._input_keys(node, step_keys)
            output_keys[node.fwi_param] = await self._calculate_index(
                context, node, weather_keys, input_keys
            )
        return output_keys

    def _input_keys(self, node: FWINode, step_keys: StepRasterKeys) -> FWIKeys:
        """
        The keys of the index rasters a node's equation reads: its previous value, e.g. FFMC
        reads the last FFMC, and this step's indices, from the latest daily step for a daily
        seed, e.g. hourly FWI reads the daily BUI.
        """
        equation = node.equation
        previous = {param: step_keys.previous_key(param) for param in equation.previous_step_inputs}
        this_step = {
            param: step_keys.daily_key(param)
            if param in self.daily_seeds
            else step_keys.output_key(param)
            for param in equation.inputs
            if isinstance(param, FWIParameter)
        }
        return previous | this_step

    async def _interpolate_from_stations(
        self,
        context: SFMSRunContext,
        step_keys: StepRasterKeys,
        station_weather: Sequence[SFMSStationWeather],
    ) -> FWIKeys:
        """
        Interpolate this step's ``previous_value_indices`` from station observations, as a job,
        in place of calculating them from a previous value.

        :return: Key of each interpolated index
        """
        logger.info(
            "Interpolating %s %s from station observations for %s",
            self.cadence.name,
            ", ".join(param.value for param in self.previous_value_indices),
            context.datetime_to_process.isoformat(),
        )
        mask_path = context.raster_addresser.get_mask_key()
        context.manifest.record_static_rasters({"mask": mask_path})
        interpolated: FWIKeys = {}
        for node in self.nodes:
            if not node.reads_previous_value:
                # only indices that need a previous value are reset: this step's value is
                # interpolated from stations instead of calculated, and the rest are calculated
                # from it
                continue
            interpolated[node.fwi_param] = await interpolate_raster(
                context,
                node.reset.job_name,
                node.fwi_param,
                step_keys.output_key(node.fwi_param),
                Interpolator(mask_path, node.reset.build_field(station_weather)),
            )
        return interpolated

    async def _seeds_exist(
        self, context: SFMSRunContext, step_keys: StepRasterKeys, params: Iterable[FWIParameter]
    ) -> bool:
        """
        Whether the seeds for ``params`` all exist, recording them in the run's manifest when so.

        Missing seeds are recorded as a failure, and FWI is skipped: a run can legitimately start
        without seeds (season start, backfills) and still produces weather.
        """
        missing = await step_keys.missing_seeds(context.s3_client, params)
        if missing:
            message = (
                f"Missing {step_keys.seed_run_type.value} seed rasters for {self.cadence.name} FWI "
                f"at {context.datetime_to_process.isoformat()}: {', '.join(missing)}"
            )
            # recorded so a run without FWI or FBP isn't reported as a success
            context.manifest.record_failure("fwi_seed_check", RuntimeError(message))
            logger.warning("Skipping FWI calculations because %s", message)
            return False
        context.manifest.record_seed_rasters(step_keys.seed_keys(params))
        return True

    async def _calculate_index(
        self,
        context: SFMSRunContext,
        node: FWINode,
        weather_keys: WeatherKeys,
        input_keys: FWIKeys,
    ) -> S3Key:
        """
        Calculate one index as a tracked job, recording it in the run's manifest.

        :return: Key of the calculated index
        """

        async def _calculate() -> FWIInputs:
            inputs = context.raster_addresser.get_fwi_inputs(
                context.datetime_to_process,
                node.fwi_param,
                context.run_type,
                weather_keys,
                input_keys,
                self.cadence,
            )
            await FWIProcessor(context.datetime_to_process).calculate_index(
                context.s3_client, multi_wps_dataset_context, node.equation, inputs
            )
            return inputs

        inputs = await context.track(node.job_name, _calculate)
        context.manifest.record_raster_output(node.fwi_param, inputs.output_key)
        return inputs.output_key


DAILY_FWI_GRAPH = FWIGraph(
    DAILY_CADENCE,
    (
        FWINode(
            FFMCCalculator(),
            SFMSRunLogJobName.FFMC_CALCULATION,
            StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field),
        ),
        FWINode(
            DMCCalculator(),
            SFMSRunLogJobName.DMC_CALCULATION,
            StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_dmc_field),
        ),
        FWINode(
            DCCalculator(),
            SFMSRunLogJobName.DC_CALCULATION,
            StationReset(SFMSRunLogJobName.DC_INTERPOLATION, build_dc_field),
        ),
        FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION),
        FWINode(BUICalculator(), SFMSRunLogJobName.BUI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.FWI_CALCULATION),
    ),
)

HOURLY_FWI_GRAPH = FWIGraph(
    HOURLY_CADENCE,
    (
        FWINode(
            HourlyFFMCCalculator(),
            SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
            StationReset(SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION, build_ffmc_field),
        ),
        FWINode(ISICalculator(), SFMSRunLogJobName.HOURLY_ISI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.HOURLY_FWI_CALCULATION),
    ),
    # FWI needs BUI, which only the daily graph calculates. Each hour reads the daily BUI in
    # effect at that hour: today's from 20:00 UTC, yesterday's before.
    daily_seeds=(FWIParameter.BUI,),
)
