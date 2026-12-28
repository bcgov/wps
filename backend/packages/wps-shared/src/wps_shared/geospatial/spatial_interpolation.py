"""
Generic spatial interpolation utilities.

This module provides reusable functions for spatial interpolation of point data,
particularly useful for weather station observations (temperature, dew point, wind, etc.).
"""

import logging
from typing import List, Optional

import numpy as np
from scipy.spatial import cKDTree

logger = logging.getLogger(__name__)

# Earth radius in meters
EARTH_RADIUS = 6371000

# IDW parameters
IDW_POWER = 2.0  # Standard IDW power parameter
SEARCH_RADIUS = 500000  # 500km search radius in meters
MAX_STATIONS = 12  # Maximum number of nearest stations to use
IDW_QUERY_WORKERS = 8  # Threads for the nearest-station search


def _unit_sphere_coordinates(lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Convert degrees to 3-D points on the unit sphere, so KD-tree distances are chord lengths."""
    lat_rad = np.radians(np.asarray(lats, dtype=np.float64))
    lon_rad = np.radians(np.asarray(lons, dtype=np.float64))
    return np.column_stack(
        [np.cos(lat_rad) * np.cos(lon_rad), np.cos(lat_rad) * np.sin(lon_rad), np.sin(lat_rad)]
    )


def _idw_weighted_average(
    distances: np.ndarray,
    values: np.ndarray,
    power: float,
    max_radians: float,
) -> np.ndarray:
    """
    Compute the IDW weighted average of each row of neighbour values.

    :param distances: Haversine distances (radians) to each query's neighbours, nearest first
    :param values: Station values for each query's neighbours, same shape as distances
    :param power: IDW power parameter
    :param max_radians: Neighbours farther than this (radians) get zero weight
    :return: One average per query, NaN where no neighbour is within range
    """
    # Threshold for exact match: 1m in radians ≈ 1.57e-7
    exact_match_threshold = 1.0 / EARTH_RADIUS
    in_range = distances <= max_radians

    # Clamp distances so exact matches don't divide by zero; those rows are overwritten below
    weights = np.where(in_range, 1.0 / np.maximum(distances, exact_match_threshold) ** power, 0.0)
    weight_sum = weights.sum(axis=1)

    averages = np.full(len(distances), np.nan)
    has_weight = weight_sum > 0
    averages[has_weight] = (weights[has_weight] * values[has_weight]).sum(axis=1) / weight_sum[
        has_weight
    ]

    # Exact match (< 1m) takes the nearest station's value exclusively
    exact_match = in_range[:, 0] & (distances[:, 0] < exact_match_threshold)
    averages[exact_match] = values[exact_match, 0]
    return averages


def idw_interpolation(
    target_lat: float | np.ndarray,
    target_lon: float | np.ndarray,
    point_lats: List[float] | np.ndarray,
    point_lons: List[float] | np.ndarray,
    point_values: List[float] | np.ndarray,
    power: float = IDW_POWER,
    search_radius: float = SEARCH_RADIUS,
    max_stations: Optional[int] = MAX_STATIONS,
) -> Optional[float] | np.ndarray:
    """
    Perform Inverse Distance Weighting (IDW) interpolation using a KD-tree nearest-neighbour search.

    Handles both single point and batch interpolation:
    - Scalar target_lat/lon: returns Optional[float]
    - Array target_lat/lon: returns np.ndarray of interpolated values

    :param target_lat: Latitude(s) of point(s) to interpolate (degrees)
    :param target_lon: Longitude(s) of point(s) to interpolate (degrees)
    :param point_lats: Latitudes for data points (degrees)
    :param point_lons: Longitudes for data points (degrees)
    :param point_values: Values at each data point
    :param power: IDW power parameter (default 2.0, higher = more local influence)
    :param search_radius: Maximum distance to consider points (meters)
    :param max_stations: Maximum number of nearest stations to use (default 12)
    :return: Interpolated value(s), None/np.nan where interpolation failed
    """
    is_batch = isinstance(target_lat, np.ndarray)

    # Convert to arrays and filter out None/NaN values
    point_lats_arr = np.asarray(point_lats, dtype=np.float64)
    point_lons_arr = np.asarray(point_lons, dtype=np.float64)
    point_values_arr = np.asarray(point_values, dtype=np.float64)
    valid_mask = ~np.isnan(point_values_arr)
    try:
        point_lats_arr = point_lats_arr[valid_mask]
        point_lons_arr = point_lons_arr[valid_mask]
        point_values_arr = point_values_arr[valid_mask]
    except IndexError:
        logger.error(
            "Input length mismatch: point_lats(%d), point_lons(%d), point_values(%d)",
            len(point_lats_arr),
            len(point_lons_arr),
            len(point_values_arr),
        )
        return np.full(len(target_lat), np.nan) if is_batch else None

    if len(point_values_arr) == 0:
        logger.error("All station values are None or NaN, cannot interpolate")
        return np.full(len(target_lat), np.nan) if is_batch else None

    # Prepare target coordinates (float64, so batch and single-point results agree)
    if is_batch:
        target_lats, target_lons = target_lat, target_lon
    else:
        target_lats = np.array([target_lat])
        target_lons = np.array([target_lon])

    # Find the nearest stations to each target, sorted nearest first. Stations beyond the search
    # radius are reported as infinitely far, so they are excluded from the weights.
    n_neighbors = (
        len(point_values_arr) if max_stations is None else min(max_stations, len(point_values_arr))
    )
    max_radians = search_radius / EARTH_RADIUS
    tree = cKDTree(_unit_sphere_coordinates(point_lats_arr, point_lons_arr))
    chords, indices = tree.query(
        _unit_sphere_coordinates(target_lats, target_lons),
        k=n_neighbors,
        distance_upper_bound=2 * np.sin(max_radians / 2),
        workers=IDW_QUERY_WORKERS,
    )
    chords = chords.reshape(len(target_lats), n_neighbors)
    indices = indices.reshape(len(target_lats), n_neighbors)

    # Convert chord lengths back to great-circle angles (radians) for the weights
    missing = np.isinf(chords)
    distances = 2 * np.arcsin(np.where(missing, 0.0, chords) / 2)
    distances[missing] = np.inf
    # Missing neighbours have an out-of-range index; they are masked out by the infinite distance
    indices = np.where(missing, 0, indices)

    # Predict
    results = _idw_weighted_average(
        distances,
        point_values_arr[indices],
        power,
        max_radians,
    )

    # Return scalar for single point, array for batch
    if not is_batch:
        return None if np.isnan(results[0]) else float(results[0])
    return results
