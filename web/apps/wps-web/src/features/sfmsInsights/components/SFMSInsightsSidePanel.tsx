import ChevronLeftRoundedIcon from '@mui/icons-material/ChevronLeftRounded'
import ChevronRightRoundedIcon from '@mui/icons-material/ChevronRightRounded'
import { Box, IconButton, Tooltip } from '@mui/material'
import { styled } from '@mui/material/styles'

const PANEL_WIDTH = '362px'

const PanelContainer = styled(Box)(({ theme }) => ({
  position: 'relative',
  flexShrink: 0,
  backgroundColor: 'white',
  borderRight: `3px solid ${theme.palette.primary.main}`
}))

const CollapseButton = styled(IconButton)(({ theme }) => ({
  position: 'absolute',
  top: '13px',
  right: '12px',
  width: '30px',
  height: '30px',
  padding: 0,
  backgroundColor: 'white',
  border: '1px solid #b8c4d4',
  borderRadius: '4px',
  color: theme.palette.primary.main,
  '&:hover': {
    backgroundColor: '#f0f0f0'
  }
}))

const ExpandButton = styled(IconButton)(({ theme }) => ({
  position: 'absolute',
  top: '13px',
  left: '100%',
  width: '30px',
  height: '30px',
  padding: 0,
  backgroundColor: theme.palette.primary.main,
  borderRadius: '0 4px 4px 0',
  boxShadow: theme.shadows[3],
  color: 'white',
  zIndex: 1000,
  '&:hover': {
    backgroundColor: theme.palette.primary.dark
  }
}))

interface SFMSInsightsSidePanelProps {
  isCollapsed: boolean
  setIsCollapsed: (isCollapsed: boolean) => void
}

const SFMSInsightsSidePanel = ({ isCollapsed, setIsCollapsed }: SFMSInsightsSidePanelProps) => {
  return (
    <PanelContainer data-testid="sfms-insights-side-panel" sx={{ width: isCollapsed ? 0 : PANEL_WIDTH }}>
      {isCollapsed ? (
        <Tooltip key="expand" title="Show panel" placement="right">
          <ExpandButton aria-label="Show panel" onClick={() => setIsCollapsed(false)}>
            <ChevronRightRoundedIcon fontSize="small" />
          </ExpandButton>
        </Tooltip>
      ) : (
        <Tooltip key="collapse" title="Hide panel">
          <CollapseButton aria-label="Hide panel" onClick={() => setIsCollapsed(true)}>
            <ChevronLeftRoundedIcon fontSize="small" />
          </CollapseButton>
        </Tooltip>
      )}
    </PanelContainer>
  )
}

export default SFMSInsightsSidePanel
