"""
The steps of an SFMS run, one module per product. Each step takes the run and the keys of the
rasters it reads, as the outputs of the steps before it; names its own output keys with the run's
addresser; records what it read and wrote in the run's manifest; and returns its output keys.
The pipelines that call them in order are ``wps_sfms.daily`` and ``wps_sfms.hourly``.
"""
