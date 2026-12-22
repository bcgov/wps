import { render, screen } from '@testing-library/react'
import { RunType } from '@wps/api/runType'
import { DateTime } from 'luxon'
import MapSelectionPill from './MapSelectionPill'

const DATE = DateTime.fromISO('2026-07-03')

const getParts = () =>
  Array.from(screen.getByTestId('map-selection-pill').querySelectorAll('span:not([aria-hidden])')).map(
    part => part.textContent
  )

describe('MapSelectionPill', () => {
  it('should show the abbreviation, date and source for daily granularity', () => {
    render(<MapSelectionPill rasterType="dc" rasterDate={DATE} hour={null} runType={RunType.ACTUAL} />)
    expect(getParts()).toEqual(['DC', 'Fri, Jul 3, 2026', 'Actual'])
  })

  it('should show the name when the layer has no abbreviation', () => {
    render(<MapSelectionPill rasterType="fuel" rasterDate={DATE} hour={null} runType={RunType.ACTUAL} />)
    expect(getParts()[0]).toBe('Fuel types')
  })

  it.each([RunType.ACTUAL, RunType.FORECAST])('should leave out the %s source for fuel types', runType => {
    render(<MapSelectionPill rasterType="fuel" rasterDate={DATE} hour={null} runType={runType} />)
    expect(getParts()).toEqual(['Fuel types', 'Fri, Jul 3, 2026'])
  })

  it('should show the date and time for hourly granularity', () => {
    render(<MapSelectionPill rasterType="ffmc" rasterDate={DATE} hour={7} runType={RunType.FORECAST} />)
    expect(getParts()).toEqual(['FFMC', 'Fri, Jul 3, 2026', '07:00', 'Forecast'])
  })

  it('should separate the parts with spaces for screen readers', () => {
    render(<MapSelectionPill rasterType="dc" rasterDate={DATE} hour={null} runType={RunType.ACTUAL} />)
    expect(screen.getByTestId('map-selection-pill').textContent).toBe('DC · Fri, Jul 3, 2026 · Actual')
  })

  it('should leave out the time when there is no date', () => {
    render(<MapSelectionPill rasterType="ffmc" rasterDate={null} hour={7} runType={RunType.ACTUAL} />)
    expect(getParts()).toEqual(['FFMC', 'Actual'])
  })

  it('should leave out the date when there is none', () => {
    render(<MapSelectionPill rasterType="dc" rasterDate={null} hour={null} runType={RunType.ACTUAL} />)
    expect(getParts()).toEqual(['DC', 'Actual'])
  })
})
