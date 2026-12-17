import { Box } from '@mui/material'
import { type ReactNode, useState } from 'react'
import SFMSInsightsSidePanel from '@/features/sfmsInsights/components/SFMSInsightsSidePanel'

interface SFMSInsightsLayoutProps {
  title: string
  subtitle: string
  /** The side panel's content consisting of sections with controls. */
  controls?: ReactNode
  /** The main content, displayed beside the side panel. */
  children: ReactNode
}

const SFMSInsightsLayout = ({ title, subtitle, controls, children }: SFMSInsightsLayoutProps) => {
  const [isSidePanelCollapsed, setIsSidePanelCollapsed] = useState<boolean>(false)

  return (
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex' }}>
      <SFMSInsightsSidePanel
        title={title}
        subtitle={subtitle}
        isCollapsed={isSidePanelCollapsed}
        setIsCollapsed={setIsSidePanelCollapsed}
      >
        {controls}
      </SFMSInsightsSidePanel>
      <Box sx={{ flex: 1, minWidth: 0, position: 'relative' }}>{children}</Box>
    </Box>
  )
}

export default SFMSInsightsLayout
