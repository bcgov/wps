import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HOURLY_RASTER_TYPES, RASTER_CONFIG } from './map/rasterConfig'
import RasterTypeDropdown from './RasterTypeDropdown'

describe('RasterTypeDropdown', () => {
  const mockSetSelectedRasterType = vi.fn()

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders all raster type options', () => {
    render(<RasterTypeDropdown selectedRasterType="fwi" setSelectedRasterType={mockSetSelectedRasterType} />)

    const dropdown = screen.getByLabelText('Data layer')
    expect(dropdown).toBeInTheDocument()
  })

  it('lists every raster type once, in menu order under group headings', () => {
    render(<RasterTypeDropdown selectedRasterType="fwi" setSelectedRasterType={mockSetSelectedRasterType} />)
    fireEvent.mouseDown(screen.getByRole('combobox'))

    const listbox = screen.getByRole('listbox')
    const headings = Array.from(listbox.querySelectorAll('.MuiListSubheader-root'))
    expect(headings.map(heading => heading.textContent)).toEqual(['FBP', 'Fuel', 'FWI', 'Weather'])
    for (const heading of headings) {
      expect(heading).not.toHaveAttribute('role')
    }

    const options = screen.getAllByRole('option').map(option => option.getAttribute('data-value'))
    expect(new Set(options)).toEqual(new Set(Object.keys(RASTER_CONFIG)))
    expect(options).toEqual([
      'sfc',
      'ros',
      'hfi',
      'tfc',
      'cfb',
      'fire_area_30min',
      'fmc',
      'ignition_probability',
      'fuel',
      'ffmc',
      'dmc',
      'dc',
      'isi',
      'bui',
      'fwi',
      'danger_rating',
      'temperature',
      'relative_humidity',
      'wind_speed',
      'wind_direction',
      'precipitation'
    ])
  })

  it('lists only the available raster types, without empty group headings', () => {
    render(
      <RasterTypeDropdown
        selectedRasterType="fwi"
        setSelectedRasterType={mockSetSelectedRasterType}
        availableRasterTypes={HOURLY_RASTER_TYPES.actual}
      />
    )
    fireEvent.mouseDown(screen.getByRole('combobox'))

    const headings = Array.from(screen.getByRole('listbox').querySelectorAll('.MuiListSubheader-root'))
    expect(headings.map(heading => heading.textContent)).toEqual(['Fuel', 'FWI', 'Weather'])
    expect(screen.getAllByRole('option').map(option => option.getAttribute('data-value'))).toEqual([
      'fuel',
      'ffmc',
      'isi',
      'fwi',
      'temperature',
      'relative_humidity',
      'wind_speed',
      'wind_direction',
      'precipitation'
    ])
  })

  it.each([
    ['ffmc', 'FWI · FFMC Fine Fuel Moisture Code'],
    ['fuel', 'Fuel · Fuel types']
  ] as const)('shows the group, abbreviation and name of %s in the closed dropdown', (rasterType, expected) => {
    render(<RasterTypeDropdown selectedRasterType={rasterType} setSelectedRasterType={mockSetSelectedRasterType} />)

    expect(screen.getByRole('combobox')).toHaveTextContent(expected)
  })

  it('disables fire weather options when rasterDataAvailable is false', () => {
    render(
      <RasterTypeDropdown
        selectedRasterType="fuel"
        setSelectedRasterType={mockSetSelectedRasterType}
        rasterDataAvailable={false}
      />
    )

    // Open the dropdown
    const dropdown = screen.getByRole('combobox')
    fireEvent.mouseDown(dropdown)

    // Check that fuel is enabled
    const fuelOption = screen.getByRole('option', { name: 'Fuel types' })
    expect(fuelOption).not.toHaveAttribute('aria-disabled', 'true')

    // Check that FWI is disabled
    const fwiOption = screen.getByRole('option', { name: 'FWI Fire Weather Index' })
    expect(fwiOption).toHaveAttribute('aria-disabled', 'true')

    // Check that BUI is disabled
    const buiOption = screen.getByRole('option', { name: 'BUI Build-Up Index' })
    expect(buiOption).toHaveAttribute('aria-disabled', 'true')

    for (const name of [
      'Danger rating',
      'TFC Total fuel consumption',
      'CFB Crown fraction burned',
      'HFI Head fire intensity',
      'Fire area (30 min)',
      'Wildfire ignition probability'
    ]) {
      expect(screen.getByRole('option', { name })).toHaveAttribute('aria-disabled', 'true')
    }
  })

  it('enables all options when rasterDataAvailable is true', () => {
    render(
      <RasterTypeDropdown
        selectedRasterType="fwi"
        setSelectedRasterType={mockSetSelectedRasterType}
        rasterDataAvailable={true}
      />
    )

    // Open the dropdown
    const dropdown = screen.getByRole('combobox')
    fireEvent.mouseDown(dropdown)

    // Check that all options are enabled
    const fuelOption = screen.getByRole('option', { name: 'Fuel types' })
    expect(fuelOption).not.toHaveAttribute('aria-disabled', 'true')

    const fwiOption = screen.getByRole('option', { name: 'FWI Fire Weather Index' })
    expect(fwiOption).not.toHaveAttribute('aria-disabled', 'true')

    const buiOption = screen.getByRole('option', { name: 'BUI Build-Up Index' })
    expect(buiOption).not.toHaveAttribute('aria-disabled', 'true')

    expect(screen.getByRole('option', { name: 'SFC Surface fuel consumption' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    )
    expect(screen.getByRole('option', { name: 'FMC Foliar moisture content' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    )
    for (const name of [
      'Danger rating',
      'TFC Total fuel consumption',
      'CFB Crown fraction burned',
      'HFI Head fire intensity',
      'Fire area (30 min)',
    ]) {
      expect(screen.getByRole('option', { name })).not.toHaveAttribute('aria-disabled', 'true')
    }
  })

  it('allows selection of danger rating when raster data is available', () => {
    render(<RasterTypeDropdown selectedRasterType="fwi" setSelectedRasterType={mockSetSelectedRasterType} />)

    fireEvent.mouseDown(screen.getByRole('combobox'))
    fireEvent.click(screen.getByRole('option', { name: 'Danger rating' }))

    expect(mockSetSelectedRasterType).toHaveBeenCalledWith('danger_rating')
  })

  it('defaults rasterDataAvailable to true when not provided', () => {
    render(<RasterTypeDropdown selectedRasterType="fwi" setSelectedRasterType={mockSetSelectedRasterType} />)

    const dropdown = screen.getByRole('combobox')
    fireEvent.mouseDown(dropdown)

    // All options should be enabled by default
    const fwiOption = screen.getByRole('option', { name: 'FWI Fire Weather Index' })
    expect(fwiOption).not.toHaveAttribute('aria-disabled', 'true')
  })

  it('prevents selection of disabled fire weather options when data unavailable', () => {
    render(
      <RasterTypeDropdown
        selectedRasterType="fuel"
        setSelectedRasterType={mockSetSelectedRasterType}
        rasterDataAvailable={false}
      />
    )

    // Open the dropdown
    const dropdown = screen.getByRole('combobox')
    fireEvent.mouseDown(dropdown)

    // Try to click a disabled option (FWI)
    const fwiOption = screen.getByRole('option', { name: 'FWI Fire Weather Index' })
    fireEvent.click(fwiOption)

    // Callback should not have been called
    expect(mockSetSelectedRasterType).not.toHaveBeenCalled()
  })

  it('allows selection of fuel when data unavailable', () => {
    render(
      <RasterTypeDropdown
        selectedRasterType="fwi"
        setSelectedRasterType={mockSetSelectedRasterType}
        rasterDataAvailable={false}
      />
    )

    // Open the dropdown
    const dropdown = screen.getByRole('combobox')
    fireEvent.mouseDown(dropdown)

    // Click fuel option
    const fuelOption = screen.getByRole('option', { name: 'Fuel types' })
    fireEvent.click(fuelOption)

    // Callback should have been called with 'fuel'
    expect(mockSetSelectedRasterType).toHaveBeenCalledWith('fuel')
  })
})
