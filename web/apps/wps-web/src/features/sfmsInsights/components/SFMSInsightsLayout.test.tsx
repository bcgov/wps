import { fireEvent, render, screen } from '@testing-library/react'
import SFMSInsightsLayout from './SFMSInsightsLayout'

// evaluates the max-width queries from theme.breakpoints.down against the given screen width
const mockScreenWidth = (width: number) => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: width <= Number(/max-width:\s*([\d.]+)px/.exec(query)?.[1]),
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn()
  }))
}

describe('SFMSInsightsLayout', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it.each([
    { width: 375, button: 'Show panel' },
    { width: 899, button: 'Show panel' },
    { width: 900, button: 'Hide panel' },
    { width: 1440, button: 'Hide panel' }
  ])('should offer "$button" initially on a $width px wide screen', ({ width, button }) => {
    mockScreenWidth(width)
    render(
      <SFMSInsightsLayout title="Map" subtitle="Single Date Metrics" controls={<div>Controls</div>}>
        <div>Main content</div>
      </SFMSInsightsLayout>
    )
    expect(screen.getByRole('button', { name: button })).toBeVisible()
  })

  it('should open the side panel on a small screen', () => {
    mockScreenWidth(375)
    render(
      <SFMSInsightsLayout title="Map" subtitle="Single Date Metrics" controls={<div>Controls</div>}>
        <div>Main content</div>
      </SFMSInsightsLayout>
    )
    expect(screen.getByText('Controls')).not.toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Show panel' }))
    expect(screen.getByText('Controls')).toBeVisible()
  })

  it('should hide the controls but keep the main content when the side panel is collapsed', () => {
    render(
      <SFMSInsightsLayout title="Map" subtitle="Single Date Metrics" controls={<div>Controls</div>}>
        <div>Main content</div>
      </SFMSInsightsLayout>
    )
    expect(screen.getByText('Controls')).toBeVisible()
    expect(screen.getByText('Main content')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Hide panel' }))
    expect(screen.getByText('Controls')).not.toBeVisible()
    expect(screen.getByText('Main content')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Show panel' }))
    expect(screen.getByText('Controls')).toBeVisible()
  })
})
