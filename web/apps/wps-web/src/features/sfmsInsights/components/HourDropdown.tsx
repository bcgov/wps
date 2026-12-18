import { Box, MenuItem, Select, type SelectChangeEvent, Typography } from '@mui/material'
import {
  CONTROL_FONT_SIZE,
  CONTROL_LABEL_SX,
  CONTROL_SELECT_SX
} from '@/features/sfmsInsights/components/sidePanelControlStyles'

const HOURS = Array.from({ length: 24 }, (_, hour) => hour)
const EMPTY_LABEL = '--:--'

export const formatHour = (hour: number) => `${String(hour).padStart(2, '0')}:00`

interface HourDropdownProps {
  selectedHour: number | null
  setSelectedHour: React.Dispatch<React.SetStateAction<number | null>>
  disabled?: boolean
}

const HourDropdown = ({ selectedHour, setSelectedHour, disabled = false }: HourDropdownProps) => {
  const handleChange = (event: SelectChangeEvent<number | ''>) => {
    setSelectedHour(Number(event.target.value))
  }

  return (
    <Box sx={{ width: 72, flexShrink: 0 }}>
      <Typography id="sfms-hour-label" sx={CONTROL_LABEL_SX}>
        Hour (PCT)
      </Typography>
      <Select<number | ''>
        labelId="sfms-hour-label"
        id="sfms-hour-select"
        // the hour doesn't apply while disabled, so show the placeholder rather than the last selection
        // may want to show 17:00 when a daily granularity is selected?
        value={disabled || selectedHour === null ? '' : selectedHour}
        onChange={handleChange}
        disabled={disabled}
        displayEmpty
        renderValue={hour => (hour === '' ? EMPTY_LABEL : formatHour(hour))}
        size="small"
        sx={CONTROL_SELECT_SX}
        MenuProps={{ slotProps: { paper: { sx: { maxHeight: 300 } } } }}
      >
        {HOURS.map(hour => (
          <MenuItem key={hour} value={hour} dense sx={{ fontSize: CONTROL_FONT_SIZE }}>
            {formatHour(hour)}
          </MenuItem>
        ))}
      </Select>
    </Box>
  )
}

export default HourDropdown
