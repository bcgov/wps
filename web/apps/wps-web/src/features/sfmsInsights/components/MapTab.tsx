import CalendarMonthIcon from '@mui/icons-material/CalendarMonth'
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined'
import LayersIcon from '@mui/icons-material/Layers'
import {
  Box,
  Checkbox,
  CircularProgress,
  FormControlLabel,
  IconButton,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography
} from '@mui/material'
import { RunType } from '@wps/api/runType'
import { getMostRecentProcessedSnowByDate } from '@wps/api/snow'
import DateOfInterestPicker from '@wps/ui/DateOfInterestPicker'
import { getDateTimeNowPDT } from '@wps/utils/date'
import { isNull } from 'lodash'
import { DateTime } from 'luxon'
import { useEffect, useState } from 'react'
import { useDispatch, useSelector } from 'react-redux'
import type { RootState } from '@/app/rootReducer'
import type { AppDispatch } from '@/app/store'
import HourDropdown from '@/features/sfmsInsights/components/HourDropdown'
import type { RasterType } from '@/features/sfmsInsights/components/map/rasterConfig'
import SFMSMap from '@/features/sfmsInsights/components/map/SFMSMap'
import RasterTypeDropdown from '@/features/sfmsInsights/components/RasterTypeDropdown'
import RunTypeDropdown from '@/features/sfmsInsights/components/RunTypeDropdown'
import SFMSInsightsLayout from '@/features/sfmsInsights/components/SFMSInsightsLayout'
import SidePanelSection from '@/features/sfmsInsights/components/SidePanelSection'
import {
  CONTROL_FONT_SIZE,
  CONTROL_HEIGHT,
  CONTROL_LABEL_SX,
  SECTION_HEADER_BACKGROUND,
  SUBHEADING_SX
} from '@/features/sfmsInsights/components/sidePanelControlStyles'
import { Granularity } from '@/features/sfmsInsights/pages/SFMSInsightsPage'
import {
  fetchSFMSInsightsBounds,
  selectCombinedSFMSInsightsBounds,
  selectLatestSFMSInsightsBounds,
  selectSFMSInsightsBounds,
  selectSFMSInsightsBoundsLoading
} from '@/features/sfmsInsights/slices/sfmsInsightsSlice'

const HOUR_GRANULARITY_INFO = 'Hour granularity is available for Weather, FFMC, ISI and FWI layers on Actual dates.'

// the controls below the date picker leave this space on the right so they line up with the picker, not the info button
const CONTROL_GAP = 6
const INFO_BUTTON_WIDTH = 32
const PICKER_ALIGNMENT_MARGIN = `${CONTROL_GAP + INFO_BUTTON_WIDTH}px`

const MapTab = () => {
  const dispatch = useDispatch<AppDispatch>()

  // state
  const [runType, setRunType] = useState<RunType>(RunType.ACTUAL)
  const [granularity, setGranularity] = useState<Granularity>(Granularity.DAILY)
  const [hour, setHour] = useState<number | null>(null)
  const [rasterType, setRasterType] = useState<RasterType>('fuel')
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

    // Query our API for the most recently processed snow coverage date <= the currently selected date.
    const fetchLastProcessedSnow = async (selectedDate: DateTime) => {
      const data = await getMostRecentProcessedSnowByDate(selectedDate)
      if (isNull(data)) {
        setSnowDate(null)
      } else {
        const newSnowDate = data.forDate
        setSnowDate(newSnowDate)
      }
    }

    fetchLastProcessedSnow(rasterDate)
  }, [rasterDate])

  /* Sections and controls to display in the side panel. */
  const controls = (
    <>
      <SidePanelSection title="Date, Time, Source" icon={<CalendarMonthIcon />}>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          {sfmsBoundsLoading ? (
            <CircularProgress size={24} />
          ) : (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: `${CONTROL_GAP}px` }}>
              <DateOfInterestPicker
                accentColor="primary.main"
                size="small"
                sx={{ flex: 1, minWidth: 0 }}
                date={rasterDate}
                updateDate={setRasterDate}
                historicalMinDate={minDate}
                historicalMaxDate={maxDate}
                currentYearMinDate={minDate}
                currentYearMaxDate={maxDate}
              />
              <Tooltip title={HOUR_GRANULARITY_INFO} describeChild enterTouchDelay={0}>
                <IconButton
                  aria-label="Date of interest information"
                  color="primary"
                  size="small"
                  sx={{ width: INFO_BUTTON_WIDTH }}
                >
                  <InfoOutlinedIcon sx={{ fontSize: '22px' }} />
                </IconButton>
              </Tooltip>
            </Box>
          )}
          <Box
            sx={{
              display: 'flex',
              alignItems: 'flex-end',
              gap: `${CONTROL_GAP}px`,
              marginRight: PICKER_ALIGNMENT_MARGIN
            }}
          >
            <Box sx={{ flexShrink: 0 }}>
              <Typography id="granularity-label" sx={CONTROL_LABEL_SX}>
                Granularity
              </Typography>
              <ToggleButtonGroup
                size="small"
                value={granularity}
                exclusive
                // null when the selected button is clicked again, in which case keep the current granularity
                onChange={(_, newGranularity: Granularity | null) => newGranularity && setGranularity(newGranularity)}
                aria-labelledby="granularity-label"
                sx={{
                  height: CONTROL_HEIGHT,
                  '& .MuiToggleButton-root': { width: 52, textTransform: 'none', fontSize: '0.75rem' },
                  // also on hover, as clicking the selected button doesn't change anything
                  '& .MuiToggleButton-root.Mui-selected, & .MuiToggleButton-root.Mui-selected:hover': {
                    backgroundColor: SECTION_HEADER_BACKGROUND
                  }
                }}
              >
                <ToggleButton value={Granularity.DAILY}>Day</ToggleButton>
                <ToggleButton value={Granularity.HOURLY}>Hour</ToggleButton>
              </ToggleButtonGroup>
            </Box>
            <HourDropdown selectedHour={hour} setSelectedHour={setHour} disabled={granularity === Granularity.DAILY} />
            <RunTypeDropdown selectedRunType={runType} setSelectedRunType={setRunType} />
          </Box>
        </Box>
      </SidePanelSection>
      <SidePanelSection title="Layers & Overlays" icon={<LayersIcon />}>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <Box sx={{ marginRight: PICKER_ALIGNMENT_MARGIN }}>
            <RasterTypeDropdown
              selectedRasterType={rasterType}
              setSelectedRasterType={setRasterType}
              rasterDataAvailable={rasterDataAvailable}
            />
          </Box>
          <Box role="group" aria-labelledby="overlays-label">
            <Typography id="overlays-label" sx={{ ...SUBHEADING_SX, mb: '4px' }}>
              Overlays
            </Typography>
            <FormControlLabel
              sx={{ margin: 0, '& .MuiFormControlLabel-label': { fontSize: CONTROL_FONT_SIZE } }}
              control={
                <Checkbox
                  size="small"
                  checked={showSnow}
                  onChange={e => setShowSnow(e.target.checked)}
                  sx={{ padding: '4px', color: 'text.primary' }}
                />
              }
              label={
                <>
                  Latest snow map{' '}
                  {snowDate && (
                    <Box component="span" sx={{ color: 'primary.main', fontWeight: 'bold' }}>
                      {snowDate.toLocaleString(DateTime.DATE_MED)}
                    </Box>
                  )}
                </>
              }
            />
          </Box>
        </Box>
      </SidePanelSection>
    </>
  )

  return (
    <SFMSInsightsLayout title="Map" subtitle="Single Date Metrics" controls={controls}>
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
