import { fireEvent, render, screen } from '@testing-library/react'
import { DateTime } from 'luxon'
import LayerAndOverlaySection from './LayerAndOverlaySection'

describe('LayerAndOverlaySection', () => {
  const setRasterType = vi.fn()
  const setShowSnow = vi.fn()

  const renderSection = (snowDate: DateTime | null = null) =>
    render(
      <LayerAndOverlaySection
        rasterType="fuel"
        setRasterType={setRasterType}
        rasterDataAvailable
        showSnow
        setShowSnow={setShowSnow}
        snowDate={snowDate}
      />
    )

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('should call setRasterType when a layer is selected', () => {
    renderSection()
    fireEvent.mouseDown(screen.getByRole('combobox'))
    fireEvent.click(screen.getByRole('option', { name: /FWI/ }))
    expect(setRasterType).toHaveBeenCalledTimes(1)
    expect(setRasterType).toHaveBeenCalledWith('fwi')
  })

  it('should call setShowSnow when the snow checkbox is toggled', () => {
    renderSection()
    const checkbox = screen.getByRole('checkbox', { name: 'Latest snow map' })
    expect(checkbox).toBeChecked()
    fireEvent.click(checkbox)
    expect(setShowSnow).toHaveBeenCalledTimes(1)
    expect(setShowSnow).toHaveBeenCalledWith(false)
  })

  it('should show the snow date when available', () => {
    renderSection(DateTime.fromISO('2025-11-02'))
    expect(screen.getByRole('checkbox', { name: 'Latest snow map Nov 2, 2025' })).toBeInTheDocument()
  })
})
