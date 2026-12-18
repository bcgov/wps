import ChevronLeftIcon from '@mui/icons-material/ChevronLeft'
import ChevronRightIcon from '@mui/icons-material/ChevronRight'
import { Box, ButtonBase } from '@mui/material'

export interface SidePanelToggleProps {
  collapsed: boolean
  onToggle: () => void
  panelId: string
}

// place this immediately after its panel in a flex row to position the open button inside the panel
const SidePanelToggle = ({ collapsed, onToggle, panelId }: SidePanelToggleProps) => {
  const label = collapsed ? 'Show side panel' : 'Hide side panel'

  return (
    <Box sx={{ position: 'relative', width: collapsed ? 32 : 0, flexShrink: 0 }}>
      {/* keep one button mounted so keyboard focus survives collapsing the panel */}
      <ButtonBase
        aria-label={label}
        aria-expanded={!collapsed}
        aria-controls={panelId}
        onClick={onToggle}
        disableRipple
        sx={{
          position: 'absolute',
          top: 8,
          left: collapsed ? 0 : -40,
          zIndex: 1,
          width: 32,
          height: collapsed ? 40 : 32,
          boxSizing: 'border-box',
          border: 1,
          borderRadius: collapsed ? '0 6px 6px 0' : '6px',
          borderColor: collapsed ? 'primary.main' : 'divider',
          bgcolor: collapsed ? 'primary.main' : 'common.white',
          color: collapsed ? 'primary.contrastText' : 'primary.main',
          '&:hover': { bgcolor: collapsed ? 'primary.dark' : 'action.hover' },
          '&.Mui-focusVisible': {
            outline: '2px solid',
            outlineColor: collapsed ? 'primary.contrastText' : 'primary.main',
            outlineOffset: -4
          }
        }}
      >
        {collapsed ? <ChevronRightIcon fontSize="small" /> : <ChevronLeftIcon fontSize="small" />}
      </ButtonBase>
    </Box>
  )
}

export default SidePanelToggle
