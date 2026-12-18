import { Box, MenuItem, Select, type SelectChangeEvent, Typography } from '@mui/material'
import { RunType } from '@wps/api/runType'
import {
  CONTROL_FONT_SIZE,
  CONTROL_LABEL_SX,
  CONTROL_SELECT_SX
} from '@/features/sfmsInsights/components/sidePanelControlStyles'

export const RUN_TYPE_LABELS: Record<RunType, string> = {
  [RunType.ACTUAL]: 'Actual',
  [RunType.FORECAST]: 'Forecast'
}

interface RunTypeDropdownProps {
  selectedRunType: RunType
  setSelectedRunType: (runType: RunType) => void
}

const RunTypeDropdown = ({ selectedRunType, setSelectedRunType }: RunTypeDropdownProps) => {
  const handleChange = (event: SelectChangeEvent<RunType>) => {
    setSelectedRunType(event.target.value as RunType)
  }

  return (
    <Box sx={{ flex: 1, minWidth: 0 }}>
      <Typography id="sfms-run-type-label" sx={CONTROL_LABEL_SX}>
        Source
      </Typography>
      <Select
        labelId="sfms-run-type-label"
        id="sfms-run-type-select"
        value={selectedRunType}
        onChange={handleChange}
        size="small"
        sx={CONTROL_SELECT_SX}
      >
        {Object.values(RunType).map(runType => (
          <MenuItem key={runType} value={runType} sx={{ fontSize: CONTROL_FONT_SIZE }}>
            {RUN_TYPE_LABELS[runType]}
          </MenuItem>
        ))}
      </Select>
    </Box>
  )
}

export default RunTypeDropdown
