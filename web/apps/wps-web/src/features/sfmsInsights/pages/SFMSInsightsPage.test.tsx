import { render, screen } from '@testing-library/react'
import { SFMS_INSIGHTS_NAME } from '@wps/utils/constants'
import { MemoryRouter } from 'react-router-dom'
import { SFMSInsightsPage } from './SFMSInsightsPage'

vi.mock('@/features/sfmsInsights/components/MapTab', () => ({
  default: () => <div data-testid="map-tab" />
}))

vi.mock('@/features/landingPage/components/Footer', () => ({
  default: () => <div data-testid="footer" />
}))

describe('SFMSInsightsPage', () => {
  it('should render the header, map tab and footer', () => {
    render(
      <MemoryRouter>
        <SFMSInsightsPage />
      </MemoryRouter>
    )
    expect(screen.getByText(SFMS_INSIGHTS_NAME)).toBeInTheDocument()
    expect(screen.getByTestId('map-tab')).toBeInTheDocument()
    expect(screen.getByTestId('footer')).toBeInTheDocument()
  })
})
