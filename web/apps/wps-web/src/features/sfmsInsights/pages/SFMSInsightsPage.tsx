import { Box } from '@mui/material'
import { GeneralHeader } from '@wps/ui/GeneralHeader'
import { SFMS_INSIGHTS_NAME } from '@wps/utils/constants'
import Footer from '@/features/landingPage/components/Footer'
import MapTab from '@/features/sfmsInsights/components/MapTab'

export enum Granularity {
  DAILY = 'daily',
  HOURLY = 'hourly'
}

export const SFMSInsightsPage = () => {
  return (
    <Box sx={{ height: '100vh', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <GeneralHeader isBeta={true} spacing={1} title={SFMS_INSIGHTS_NAME} />
      <MapTab />
      <Footer />
    </Box>
  )
}
