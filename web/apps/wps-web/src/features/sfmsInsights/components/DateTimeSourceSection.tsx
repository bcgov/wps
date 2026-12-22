import CalendarMonthIcon from '@mui/icons-material/CalendarMonth'
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined'
import { Box, CircularProgress, IconButton, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material'
import type { RunType } from '@wps/api/runType'
import DateOfInterestPicker from '@wps/ui/DateOfInterestPicker'
import type { DateTime } from 'luxon'
import type { Dispatch, SetStateAction } from 'react'
import HourDropdown from '@/features/sfmsInsights/components/HourDropdown'
import RunTypeDropdown from '@/features/sfmsInsights/components/RunTypeDropdown'
import SidePanelSection from '@/features/sfmsInsights/components/SidePanelSection'
import {
  CONTROL_GAP,
  CONTROL_HEIGHT,
  CONTROL_LABEL_SX,
  INFO_BUTTON_WIDTH,
  PICKER_ALIGNMENT_MARGIN,
  SECTION_HEADER_BACKGROUND
} from '@/features/sfmsInsights/components/sidePanelControlStyles'
import { Granularity } from '@/features/sfmsInsights/pages/SFMSInsightsPage'

const HOUR_GRANULARITY_INFO = 'Hour granularity is available for Weather, FFMC, ISI and FWI layers on Actual dates.'

interface DateTimeSourceSectionProps {
  isLoading: boolean
  date: DateTime | null
  setDate: (date: DateTime) => void
  minDate: DateTime
  maxDate: DateTime
  granularity: Granularity
  setGranularity: (granularity: Granularity) => void
  hour: number | null
  setHour: Dispatch<SetStateAction<number | null>>
  runType: RunType
  setRunType: (runType: RunType) => void
}

/* Date, time and source controls for the side panel. */
const DateTimeSourceSection = ({
  isLoading,
  date,
  setDate,
  minDate,
  maxDate,
  granularity,
  setGranularity,
  hour,
  setHour,
  runType,
  setRunType
}: DateTimeSourceSectionProps) => {
  return (
    <SidePanelSection title="Date, Time, Source" icon={<CalendarMonthIcon />}>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {isLoading ? (
          <CircularProgress size={24} />
        ) : (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: `${CONTROL_GAP}px` }}>
            <DateOfInterestPicker
              accentColor="primary.main"
              size="small"
              sx={{ flex: 1, minWidth: 0 }}
              date={date}
              updateDate={setDate}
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
  )
}

export default DateTimeSourceSection
