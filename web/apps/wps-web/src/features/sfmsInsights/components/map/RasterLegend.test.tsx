import { fireEvent, render, screen } from '@testing-library/react'
import RasterLegend from './RasterLegend'
import { RASTER_CONFIG, type RasterType } from './rasterConfig'

describe('RasterLegend', () => {
  it.each((Object.keys(RASTER_CONFIG) as RasterType[]).filter(type => RASTER_CONFIG[type].group === 'fbp'))(
    'should include separate Non-fuel and Water entries for %s',
    rasterType => {
      render(<RasterLegend rasterType={rasterType} />)
      expect(screen.getByText('Non-fuel')).toBeInTheDocument()
      expect(screen.getByText('Water')).toBeInTheDocument()
      expect(screen.getByText(RASTER_CONFIG[rasterType].label)).toBeInTheDocument()
    }
  )

  it.each(['temperature', 'fwi'] as const)('should not add Non-fuel to %s', rasterType => {
    render(<RasterLegend rasterType={rasterType} />)
    expect(screen.queryByText('Non-fuel')).not.toBeInTheDocument()
    expect(screen.queryByText('Water')).not.toBeInTheDocument()
  })

  it('should be expanded by default', () => {
    render(<RasterLegend rasterType="fwi" />)
    expect(screen.getByText(RASTER_CONFIG.fwi.label)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Hide legend' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show legend' })).not.toBeInTheDocument()
  })

  it('should collapse to a button and expand again', () => {
    render(<RasterLegend rasterType="fwi" />)

    fireEvent.click(screen.getByRole('button', { name: 'Hide legend' }))
    expect(screen.queryByText(RASTER_CONFIG.fwi.label)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Hide legend' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Show legend' }))
    expect(screen.getByText(RASTER_CONFIG.fwi.label)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show legend' })).not.toBeInTheDocument()
  })

  it('should stay collapsed when the raster type changes', () => {
    const { rerender } = render(<RasterLegend rasterType="fwi" />)
    fireEvent.click(screen.getByRole('button', { name: 'Hide legend' }))

    rerender(<RasterLegend rasterType="temperature" />)
    expect(screen.queryByText(RASTER_CONFIG.temperature.label)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show legend' })).toBeInTheDocument()
  })
})
