"""Application wiring for the authoritative simulation execution pipeline.

This module is the single place where a plant is turned into a live, bound,
engine-bound plant instance:

    plant topology config  ->  built plant  ->  engine  ->  runner thread

The plant is built on application **start-up** (so the API never depends on a
module-level global) and released on **shutdown** (so the execution thread
terminates and every plugin is stopped).

Typical usage::

    from backend.app.simulation.application import init_simulation, close_simulation

    async def lifespan(app: FastAPI):
        init_simulation(app)
        yield
        close_simulation(app)
"""

import logging
from typing import Any

import yaml

from backend.app.core.config import settings
from backend.app.simulation.runtime import (
    get_simulation_runtime,
)
from backend.app.topology.factory import PlantTopologyFactory

logger = logging.getLogger(__name__)


def _no_plant(message: str, runtime: Any, app: Any) -> dict[str, Any]:
    """Bind the runtime without a plant and report why there is none.

    The engine stays attached but detached from a plant, which is the state the
    telemetry endpoints already answer in. The reason is carried in the
    returned status so that the start-up log and the API agree on it.
    """
    if app is not None:
        runtime.bind_to_app(app)
    return {
        "plant_configured": False,
        "engine_state": "NOT_CONNECTED",
        "message": message,
    }


def init_simulation(app: Any = None) -> dict[str, Any]:
    """Build the configured plant and bind it to the application-scoped runtime.

    The plant is constructed from ``settings.TOPOLOGY_CONFIG_PATH`` (an explicit,
    documented configuration) and the engine configuration is derived from the
    ``SIMULATION_*`` settings. When no topology path is configured, the engine
    starts detached (``NOT_CONNECTED``) so the application still serves the
    telemetry endpoints while a plant is built by another controller component.

    A topology that cannot be read or parsed is reported as an error and the
    platform starts **without** a plant rather than refusing to start at all: a
    missing file is a configuration mistake, and a plant that does not exist is
    the safe state — no control action can reach equipment that was never
    built. The reason is logged at error level and carried in the returned
    status, so it is never swallowed.

    An **illustrative** plant is refused in production. The reference plant
    carries representative parameters that were not validated against any
    manufacturer document (`AGENTS.md` §2.13, §2.14), so it must never stand in
    for the configuration of a real deployment.

    Returns:
        A status dict describing the plant and the engine configuration.
    """
    topology_path = settings.TOPOLOGY_CONFIG_PATH
    runtime = get_simulation_runtime(app=app)
    if topology_path:
        try:
            topology_config = PlantTopologyFactory.load_config_from_yaml(topology_path)
        except (OSError, ValueError, yaml.YAMLError) as err:
            logger.error("The configured topology '%s' could not be read: %s", topology_path, err)
            return _no_plant(
                f"The configured topology '{topology_path}' could not be read: {err}",
                runtime,
                app,
            )

        if settings.ENVIRONMENT == "production" and topology_config.illustrative:
            logger.warning(
                "Refusing to build the illustrative plant '%s' in a production "
                "environment: its parameters are not validated against any "
                "manufacturer document, so they must never stand in for the "
                "configuration of a real deployment. Set TOPOLOGY_CONFIG_PATH to "
                "the topology of the deployment's own plant.",
                topology_config.plant_id,
            )
            return _no_plant(
                "The configured topology is illustrative and is refused in production; "
                "set TOPOLOGY_CONFIG_PATH to the topology of this deployment's plant.",
                runtime,
                app,
            )

        plant = PlantTopologyFactory().build_plant(
            topology_config,
            sim_config=settings.create_simulation_configuration(),
            source_path=topology_path,
        )
        if app is not None:
            runtime.bind_to_app(app)
        runtime.attach_plant(plant)
        logger.info(
            "Plant built: %s (%s; %d containers, %d PCS, %d transformers, %d meters)",
            plant.topology_config.name,
            plant.topology_config.plant_id,
            len(plant.battery_systems),
            len(plant.pcs_units),
            len(plant.transformers),
            len(plant.meters),
        )
        return {
            "plant_configured": True,
            "plant_topic": topology_config.plant_id,
            "runtime": runtime.status(),
        }

    logger.info("No TOPOLOGY_CONFIG_PATH configured; starting without a plant instance.")
    return _no_plant(
        "No topology path configured: engine is attached, no plant.",
        runtime,
        app,
    )


def close_simulation(app: Any = None) -> None:
    """Stop the execution thread, release the engine and shut down the plugins."""
    runtime = get_simulation_runtime(app=app)
    runtime.shutdown()
    runtime.drop()
    logger.info("Simulation runtime released.")
