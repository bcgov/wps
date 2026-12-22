import * as Sentry from '@sentry/react'
import { RunType } from '@wps/api/runType'
import { getMostRecentProcessedSnowByDate } from '@wps/api/snow'
import { getDateTimeNowPDT } from '@wps/utils/date'
import { DateTime } from 'luxon'
import { useEffect, useState } from 'react'
import { useDispatch, useSelector } from 'react-redux'
import type { RootState } from '@/app/rootReducer'
import type { AppDispatch } from '@/app/store'
import DateTimeSourceSection from '@/features/sfmsInsights/components/DateTimeSourceSection'
import LayerAndOverlaySection from '@/features/sfmsInsights/components/LayerAndOverlaySection'
import { HOURLY_RASTER_TYPES, type RasterType } from '@/features/sfmsInsights/components/map/rasterConfig'
import SFMSMap from '@/features/sfmsInsights/components/map/SFMSMap'
import SFMSInsightsLayout from '@/features/sfmsInsights/components/SFMSInsightsLayout'
import { Granularity } from '@/features/sfmsInsights/pages/SFMSInsightsPage'
import {
  fetchSFMSInsightsBounds,
  selectCombinedSFMSInsightsBounds,
  selectLatestSFMSInsightsBounds,
  selectSFMSInsightsBounds,
  selectSFMSInsightsBoundsLoading
} from '@/features/sfmsInsights/slices/sfmsInsightsSlice'

const MapTab = () => {
  const dispatch = useDispatch<AppDispatch>()

  // state
  const [runType, setRunType] = useState<RunType>(RunType.ACTUAL)
  const [granularity, setGranularity] = useState<Granularity>(Granularity.DAILY)
  const [hour, setHour] = useState<number | null>(null)
  const [selectedRasterType, setSelectedRasterType] = useState<RasterType>('fuel')
  const [rasterDate, setRasterDate] = useState<DateTime | null>(getDateTimeNowPDT())
  const [snowDate, setSnowDate] = useState<DateTime | null>(null)
  const [showSnow, setShowSnow] = useState<boolean>(true)
  const [minDate, setMinDate] = useState<DateTime>(
    DateTime.fromObject({ day: 1, month: 1, year: getDateTimeNowPDT().year })
  )
  const [maxDate, setMaxDate] = useState<DateTime>(getDateTimeNowPDT().plus({ days: 10 }))

  // selectors
  const sfmsBounds = useSelector(selectSFMSInsightsBounds)
  const sfmsBoundsLoading = useSelector(selectSFMSInsightsBoundsLoading)
  const combinedBounds = useSelector(selectCombinedSFMSInsightsBounds)
  const latestActualBounds = useSelector(selectLatestSFMSInsightsBounds)
  const latestSelectedBounds = useSelector((state: RootState) => selectLatestSFMSInsightsBounds(state, runType))

  // derived values
  const rasterDataAvailable = !!latestSelectedBounds?.maximum
  const availableRasterTypes = granularity === Granularity.HOURLY ? HOURLY_RASTER_TYPES[runType] : undefined
  // show fuel while the selected layer isn't available, keeping the selection for when it is again
  const rasterType =
    availableRasterTypes && !availableRasterTypes.includes(selectedRasterType) ? 'fuel' : selectedRasterType

  // effects
  useEffect(() => {
    if (sfmsBounds !== undefined || sfmsBoundsLoading) {
      return
    }

    dispatch(fetchSFMSInsightsBounds())
  }, [dispatch, sfmsBounds, sfmsBoundsLoading])

  // initialize from actual bounds so source changes do not move the date, while retaining today's fallback if empty
  useEffect(() => {
    if (latestActualBounds?.maximum) {
      const latestDate = DateTime.fromISO(latestActualBounds.maximum)
      setRasterDate(currentDate => (currentDate?.toISODate() === latestDate.toISODate() ? currentDate : latestDate))
    }
  }, [latestActualBounds])

  // expose the combined actual and forecast range while preserving fallback limits when either bound is unavailable
  useEffect(() => {
    if (combinedBounds?.maximum) {
      setMaxDate(DateTime.fromISO(combinedBounds.maximum))
    }
    if (combinedBounds?.minimum) {
      setMinDate(DateTime.fromISO(combinedBounds.minimum))
    }
  }, [combinedBounds])

  useEffect(() => {
    // Only fetch snow data once rasterDate is set
    if (!rasterDate) {
      return
    }

    // Ignore responses for a date that is no longer selected
    let ignore = false

    // Query our API for the most recently processed snow coverage date <= the currently selected date.
    const fetchLastProcessedSnow = async (selectedDate: DateTime) => {
      try {
        const data = await getMostRecentProcessedSnowByDate(selectedDate)
        if (!ignore) {
          setSnowDate(data?.forDate ?? null)
        }
      } catch (error) {
        Sentry.captureException(error)
        if (!ignore) {
          setSnowDate(null)
        }
      }
    }

    void fetchLastProcessedSnow(rasterDate)

    return () => {
      ignore = true
    }
  }, [rasterDate])

  const sidePanelSections = (
    <>
      <DateTimeSourceSection
        isLoading={sfmsBoundsLoading}
        date={rasterDate}
        setDate={setRasterDate}
        minDate={minDate}
        maxDate={maxDate}
        granularity={granularity}
        setGranularity={setGranularity}
        hour={hour}
        setHour={setHour}
        runType={runType}
        setRunType={setRunType}
      />
      <LayerAndOverlaySection
        rasterType={rasterType}
        setRasterType={setSelectedRasterType}
        rasterDataAvailable={rasterDataAvailable}
        availableRasterTypes={availableRasterTypes}
        showSnow={showSnow}
        setShowSnow={setShowSnow}
        snowDate={snowDate}
      />
    </>
  )

  return (
    <SFMSInsightsLayout title="Map" subtitle="Single Date Metrics" controls={sidePanelSections}>
      <SFMSMap
        snowDate={snowDate}
        rasterDate={rasterDate}
        rasterType={rasterType}
        runType={runType}
        showSnow={showSnow}
        granularity={granularity}
        hour={granularity === Granularity.HOURLY ? hour : null}
      />
    </SFMSInsightsLayout>
  )
}

export default MapTab
