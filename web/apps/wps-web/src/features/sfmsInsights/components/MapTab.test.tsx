import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { getMostRecentProcessedSnowByDate } from '@wps/api/snow'
import { getDateTimeNowPDT } from '@wps/utils/date'
import { DateTime } from 'luxon'
import { Provider } from 'react-redux'
import type { Mock } from 'vitest'
import { createTestStore } from '@/test/testUtils'
import MapTab from './MapTab'
import { HOURLY_RASTER_TYPES } from './map/rasterConfig'

const TODAY = '2025-11-02'
const TODAY_LABEL = 'Nov 2, 2025'
// the date selected by the mock date picker
const PICKED_DATE = '2025-12-15'

const BOUNDS = {
  '2024': {
    actual: { minimum: '2024-01-01', maximum: '2024-12-31' }
  },
  '2025': {
    actual: { minimum: '2025-01-01', maximum: TODAY },
    forecast: { minimum: '2025-11-03', maximum: '2025-11-05' }
  }
}
const EARLIEST_BOUND = BOUNDS['2024'].actual.minimum
const LATEST_BOUND = BOUNDS['2025'].forecast.maximum

// MapTab's date limits when there are no bounds: the start of this year to 10 days from today
const DEFAULT_MIN_DATE = '2025-01-01'
const DEFAULT_MAX_DATE = '2025-11-12'

vi.mock('@wps/api/snow', () => ({
  getMostRecentProcessedSnowByDate: vi.fn()
}))

vi.mock('@wps/utils/date', () => ({
  getDateTimeNowPDT: vi.fn()
}))

vi.mock('@/features/sfmsInsights/components/map/SFMSMap', () => {
  return {
    default: ({
      showSnow,
      snowDate,
      rasterDate,
      rasterType,
      runType,
      granularity,
      hour
    }: {
      showSnow: boolean
      snowDate: DateTime | null
      rasterDate: DateTime | null
      rasterType: string
      runType: string
      granularity: string
      hour: number | null
    }) => (
      <div
        data-testid="sfms-map"
        data-show-snow={showSnow}
        data-snow-date={snowDate?.toISO() ?? 'null'}
        data-raster-date={rasterDate?.toISO() ?? 'null'}
        data-raster-type={rasterType}
        data-run-type={runType}
        data-granularity={granularity}
        data-hour={hour ?? 'null'}
      >
        Mock SFMS Map
      </div>
    )
  }
})

vi.mock('@wps/utils/vectorLayerUtils', () => ({
  getStyleJson: vi.fn(),
  createVectorTileLayer: vi.fn()
}))

vi.mock('@wps/ui', () => ({
  GeneralHeader: () => <div data-testid="general-header">Mock Header</div>,
  StyledFormControl: ({ children }: { children?: unknown }) => <div>{children as any}</div>,
  theme: { palette: { warning: { main: '#fff', contrastText: '#000' } }, spacing: () => '8px' }
}))

vi.mock('@wps/ui/DateOfInterestPicker', () => ({
  default: ({
    date,
    updateDate,
    historicalMinDate,
    historicalMaxDate,
    currentYearMinDate,
    currentYearMaxDate,
    disabled
  }: {
    date: DateTime | null
    updateDate: (date: DateTime) => void
    historicalMinDate?: DateTime
    historicalMaxDate?: DateTime
    currentYearMinDate?: DateTime
    currentYearMaxDate?: DateTime
    disabled?: boolean
  }) => (
    <div data-testid="date-picker" data-disabled={disabled}>
      <button type="button" data-testid="change-date-button" onClick={() => updateDate(DateTime.fromISO(PICKED_DATE))}>
        Change Date
      </button>
      <span data-testid="current-date">{date?.toISODate() ?? 'null'}</span>
      <span data-testid="historical-min-date">{historicalMinDate?.toISODate() ?? 'null'}</span>
      <span data-testid="historical-max-date">{historicalMaxDate?.toISODate() ?? 'null'}</span>
      <span data-testid="current-year-min-date">{currentYearMinDate?.toISODate() ?? 'null'}</span>
      <span data-testid="current-year-max-date">{currentYearMaxDate?.toISODate() ?? 'null'}</span>
    </div>
  )
}))

vi.mock('@/features/sfmsInsights/components/RasterTypeDropdown', () => ({
  default: ({
    rasterDataAvailable,
    availableRasterTypes,
    setSelectedRasterType
  }: {
    rasterDataAvailable?: boolean
    availableRasterTypes?: string[]
    setSelectedRasterType: (rasterType: string) => void
  }) => (
    <div
      data-testid="raster-type-dropdown"
      data-raster-data-available={rasterDataAvailable}
      data-available-raster-types={availableRasterTypes?.join() ?? 'all'}
    >
      <button type="button" onClick={() => setSelectedRasterType('dmc')}>
        Select DMC
      </button>
      <button type="button" onClick={() => setSelectedRasterType('ffmc')}>
        Select FFMC
      </button>
    </div>
  )
}))

describe('MapTab', () => {
  class ResizeObserver {
    observe() {
      // mock no-op
    }
    unobserve() {
      // mock no-op
    }
    disconnect() {
      // mock no-op
    }
  }
  globalThis.ResizeObserver = ResizeObserver

  const defaultAuthentication = {
    isAuthenticated: true,
    error: null,
    token: 'test-token',
    authenticating: false,
    tokenRefreshed: false,
    idToken: undefined,
    idir: undefined,
    email: undefined,
    roles: []
  }

  const defaultSFMSInsights = {
    sfmsBoundsError: null,
    sfmsBoundsLoading: false,
    sfmsBounds: BOUNDS
  }

  const renderWithStore = (sfmsBounds: any = defaultSFMSInsights.sfmsBounds) => {
    const store = createTestStore({
      authentication: defaultAuthentication,
      sfmsInsights: {
        ...defaultSFMSInsights,
        sfmsBounds
      }
    })
    return render(
      <Provider store={store}>
        <MapTab />
      </Provider>
    )
  }

  const waitForPageLoad = async () => {
    // Wait for SFMS bounds loading to complete
    // Either the loading spinner disappears, or the date picker appears
    await waitFor(
      () => {
        const hasDatePicker = screen.queryByTestId('date-picker') !== null
        const hasNoSpinner = screen.queryByRole('progressbar') === null
        expect(hasDatePicker || hasNoSpinner).toBe(true)
      },
      { timeout: 3000 }
    )
  }

  beforeEach(() => {
    vi.clearAllMocks()
    ;(getMostRecentProcessedSnowByDate as Mock).mockResolvedValue({
      forDate: DateTime.fromISO(TODAY),
      processedDate: DateTime.fromISO(TODAY),
      snowSource: 'viirs'
    })
    ;(getDateTimeNowPDT as Mock).mockReturnValue(DateTime.fromISO(TODAY))
  })

  it('should set rasterDate to the latest actual bound rather than today', async () => {
    const latestActual = '2025-10-15'
    renderWithStore({
      '2025': {
        actual: { minimum: '2025-05-01', maximum: latestActual },
        forecast: BOUNDS['2025'].forecast
      }
    })
    await waitForPageLoad()

    expect(screen.getByTestId('sfms-map').dataset.rasterDate).toContain(latestActual)
    expect(screen.getByTestId('current-date')).toHaveTextContent(latestActual)
  })

  it('should show the fuel grid by default', async () => {
    renderWithStore()
    await waitForPageLoad()

    const map = screen.getByTestId('sfms-map')
    expect(map).toHaveAttribute('data-raster-type', 'fuel')
  })

  it('should show actuals by default', async () => {
    renderWithStore()
    await waitForPageLoad()

    expect(screen.getByRole('combobox', { name: 'Source' })).toHaveTextContent('Actual')
    expect(screen.getByTestId('sfms-map')).toHaveAttribute('data-run-type', 'actual')
  })

  it('should keep the selected date when switching to forecast raster data', async () => {
    renderWithStore()
    await waitForPageLoad()

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }))
    fireEvent.click(screen.getByRole('option', { name: 'Forecast' }))

    await waitFor(() => {
      expect(screen.getByTestId('current-date')).toHaveTextContent(TODAY)
      expect(screen.getByTestId('historical-min-date')).toHaveTextContent(EARLIEST_BOUND)
      expect(screen.getByTestId('historical-max-date')).toHaveTextContent(LATEST_BOUND)
      expect(screen.getByTestId('sfms-map')).toHaveAttribute('data-run-type', 'forecast')
      expect(getMostRecentProcessedSnowByDate).toHaveBeenCalledTimes(1)
    })
  })

  it('should keep date selection available when forecasts are unavailable', async () => {
    renderWithStore({
      '2025': { actual: BOUNDS['2025'].actual }
    })
    await waitForPageLoad()

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }))
    fireEvent.click(screen.getByRole('option', { name: 'Forecast' }))

    await waitFor(() => {
      expect(screen.getByTestId('current-date')).toHaveTextContent(TODAY)
      expect(screen.getByTestId('date-picker')).not.toHaveAttribute('data-disabled')
      expect(screen.getByTestId('raster-type-dropdown')).toHaveAttribute('data-raster-data-available', 'false')
      expect(screen.getByTestId('sfms-map')).toHaveAttribute('data-run-type', 'forecast')
    })
  })

  it('should set date picker max date based on SFMS bounds', async () => {
    renderWithStore()
    await waitForPageLoad()

    // The date picker should use the combined maximum bound
    const datePicker = screen.getByTestId('date-picker')
    expect(datePicker).toBeInTheDocument()
  })

  it('should render the snow checkbox', async () => {
    renderWithStore()
    await waitForPageLoad()
    const checkbox = screen.getByRole('checkbox', { name: /latest snow map/i })
    expect(checkbox).toBeInTheDocument()
  })

  it('should have the snow checkbox checked by default', async () => {
    renderWithStore()
    await waitForPageLoad()
    const checkbox = screen.getByRole('checkbox', { name: /latest snow map/i }) as HTMLInputElement
    expect(checkbox.checked).toBe(true)
  })

  it('should toggle snow checkbox when clicked', async () => {
    renderWithStore()
    await waitForPageLoad()

    const checkbox = screen.getByRole('checkbox', { name: /latest snow map/i }) as HTMLInputElement
    expect(checkbox.checked).toBe(true)

    fireEvent.click(checkbox)
    expect(checkbox.checked).toBe(false)

    fireEvent.click(checkbox)
    expect(checkbox.checked).toBe(true)
  })

  it('should pass showSnow prop to SFMSMap when checkbox is checked', async () => {
    renderWithStore()
    await waitForPageLoad()

    const map = screen.getByTestId('sfms-map')
    expect(map).toHaveAttribute('data-show-snow', 'true')
  })

  it('should pass showSnow=false to SFMSMap when checkbox is unchecked', async () => {
    renderWithStore()
    await waitForPageLoad()

    const checkbox = screen.getByRole('checkbox', { name: /latest snow map/i })
    fireEvent.click(checkbox)

    await waitFor(() => {
      const map = screen.getByTestId('sfms-map')
      expect(map).toHaveAttribute('data-show-snow', 'false')
    })
  })

  it('should render raster type dropdown next to snow checkbox', async () => {
    renderWithStore()
    await waitForPageLoad()

    const rasterDropdown = screen.getByTestId('raster-type-dropdown')
    const snowCheckbox = screen.getByRole('checkbox', { name: /latest snow map/i })

    expect(rasterDropdown).toBeInTheDocument()
    expect(snowCheckbox).toBeInTheDocument()
  })

  it('should fetch snow data on mount with initial rasterDate', async () => {
    renderWithStore()
    await waitForPageLoad()

    expect(getMostRecentProcessedSnowByDate).toHaveBeenCalledWith(DateTime.fromISO(TODAY))
  })

  it('should pass fetched snow date to SFMSMap', async () => {
    renderWithStore()
    await waitForPageLoad()

    const map = screen.getByTestId('sfms-map')
    const snowDate = map.dataset.snowDate
    expect(snowDate).toContain(`${TODAY}T00:00:00`)
  })

  it('should display snow date in checkbox label when available', async () => {
    renderWithStore()
    await waitForPageLoad()

    const checkbox = screen.getByRole('checkbox', { name: `Latest snow map ${TODAY_LABEL}` })
    expect(checkbox).toBeInTheDocument()
  })

  it('should display "Latest snow map" without date when no snow data available', async () => {
    ;(getMostRecentProcessedSnowByDate as Mock).mockResolvedValue(null)

    renderWithStore()
    await waitForPageLoad()

    const checkbox = screen.getByRole('checkbox', { name: 'Latest snow map' })
    expect(checkbox).toBeInTheDocument()
  })

  it('should clear the snow date when a refetch fails', async () => {
    renderWithStore()
    await waitForPageLoad()
    expect(await screen.findByRole('checkbox', { name: `Latest snow map ${TODAY_LABEL}` })).toBeInTheDocument()
    ;(getMostRecentProcessedSnowByDate as Mock).mockRejectedValueOnce(new Error('Network Error'))
    fireEvent.click(screen.getByTestId('change-date-button'))

    expect(await screen.findByRole('checkbox', { name: 'Latest snow map' })).toBeInTheDocument()
  })

  it('should refetch snow data when rasterDate changes', async () => {
    ;(getMostRecentProcessedSnowByDate as Mock)
      .mockResolvedValueOnce({
        forDate: DateTime.fromISO(TODAY),
        processedDate: DateTime.fromISO(TODAY),
        snowSource: 'viirs'
      })
      .mockResolvedValueOnce({
        forDate: DateTime.fromISO(PICKED_DATE),
        processedDate: DateTime.fromISO(PICKED_DATE),
        snowSource: 'viirs'
      })

    renderWithStore()
    await waitForPageLoad()

    // Wait for initial fetch
    expect(getMostRecentProcessedSnowByDate).toHaveBeenCalledWith(DateTime.fromISO(TODAY))

    // Change the date
    const changeDateButton = screen.getByTestId('change-date-button')
    fireEvent.click(changeDateButton)

    // Verify snow data is refetched with the new date
    await waitFor(() => {
      expect(getMostRecentProcessedSnowByDate).toHaveBeenCalledWith(DateTime.fromISO(PICKED_DATE))
      expect(getMostRecentProcessedSnowByDate).toHaveBeenCalledTimes(2)
    })

    // Verify the new snow date is passed to the map
    await waitFor(() => {
      const map = screen.getByTestId('sfms-map')
      const snowDate = map.dataset.snowDate
      expect(snowDate).toContain(`${PICKED_DATE}T00:00:00`)
    })
  })

  it('should set maxDate from combined Actual and Forecast bounds', async () => {
    renderWithStore()
    await waitForPageLoad()

    const maxDate = screen.getByTestId('historical-max-date')
    expect(maxDate.textContent).toBe(LATEST_BOUND)
  })

  it('should set minDate from combined Actual and Forecast bounds', async () => {
    renderWithStore()
    await waitForPageLoad()

    const minDate = screen.getByTestId('historical-min-date')
    expect(minDate.textContent).toBe(EARLIEST_BOUND)
  })

  it('should pass both min and max dates to DateOfInterestPicker', async () => {
    renderWithStore()
    await waitForPageLoad()

    const minDate = screen.getByTestId('current-year-min-date')
    const maxDate = screen.getByTestId('current-year-max-date')

    expect(minDate.textContent).toBe(EARLIEST_BOUND)
    expect(maxDate.textContent).toBe(LATEST_BOUND)
  })

  it('should update minDate when combined bounds change', async () => {
    const minimum = '2025-05-01'
    renderWithStore({
      '2025': {
        actual: {
          minimum,
          maximum: '2025-10-15'
        }
      }
    })
    await waitForPageLoad()

    const minDate = screen.getByTestId('historical-min-date')
    expect(minDate.textContent).toBe(minimum)
  })

  it('should set rasterDate to today when latestBounds is null', async () => {
    renderWithStore(null)

    // Wait for fetch to complete
    await waitFor(() => {
      expect(screen.getByTestId('date-picker')).toBeInTheDocument()
    })

    const currentDate = screen.getByTestId('current-date')
    expect(currentDate.textContent).toBe(TODAY)
    expect(screen.getByTestId('date-picker')).not.toHaveAttribute('data-disabled')

    // Min/max dates should use default values
    const minDate = screen.getByTestId('historical-min-date')
    const maxDate = screen.getByTestId('historical-max-date')
    expect(minDate.textContent).toBe(DEFAULT_MIN_DATE)
    expect(maxDate.textContent).toBe(DEFAULT_MAX_DATE)
  })

  it('should set rasterDate to today when latestBounds.maximum is empty', async () => {
    const minimum = '2025-05-01'
    renderWithStore({
      '2025': {
        actual: {
          minimum,
          maximum: ''
        }
      }
    })
    await waitForPageLoad()

    const datePicker = screen.getByTestId('date-picker')
    expect(datePicker).toBeInTheDocument()

    const currentDate = screen.getByTestId('current-date')
    expect(currentDate.textContent).toBe(TODAY)
    expect(datePicker).not.toHaveAttribute('data-disabled')

    // minDate should be set from bounds
    const minDate = screen.getByTestId('historical-min-date')
    expect(minDate.textContent).toBe(minimum)
  })

  it('should not set minDate when earliestBounds.minimum is empty', async () => {
    renderWithStore({
      '2025': {
        actual: {
          minimum: '',
          maximum: '2025-10-15'
        }
      }
    })
    await waitForPageLoad()

    const minDate = screen.getByTestId('historical-min-date')

    // minDate should use default value since earliestBounds.minimum is empty
    expect(minDate.textContent).toBe(DEFAULT_MIN_DATE)
  })

  it('should set rasterDate to today when all years have empty maximum', async () => {
    const minimum = '2024-01-01'
    renderWithStore({
      '2024': {
        actual: {
          minimum,
          maximum: ''
        }
      },
      '2025': {
        actual: {
          minimum: '',
          maximum: ''
        }
      }
    })
    await waitForPageLoad()

    const datePicker = screen.getByTestId('date-picker')
    expect(datePicker).toBeInTheDocument()

    const currentDate = screen.getByTestId('current-date')
    expect(currentDate.textContent).toBe(TODAY)
    expect(datePicker).not.toHaveAttribute('data-disabled')

    // minDate should be set from 2024 bounds
    const minDate = screen.getByTestId('historical-min-date')
    expect(minDate.textContent).toBe(minimum)
  })

  it('should disable raster dropdown options when no SFMS bounds data available', async () => {
    renderWithStore(null)

    const dropdown = screen.getByTestId('raster-type-dropdown')
    expect(dropdown).toHaveAttribute('data-raster-data-available', 'false')
  })

  it('should enable raster dropdown options when SFMS bounds data available', async () => {
    renderWithStore()
    await waitForPageLoad()

    const dropdown = screen.getByTestId('raster-type-dropdown')
    expect(dropdown).toHaveAttribute('data-raster-data-available', 'true')
  })

  it('should collapse and expand the side panel while keeping the map', async () => {
    renderWithStore()
    await waitForPageLoad()

    fireEvent.click(screen.getByRole('button', { name: 'Hide panel' }))
    expect(screen.getByRole('button', { name: 'Show panel' })).toBeInTheDocument()
    expect(screen.getByTestId('sfms-map')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Show panel' }))
    expect(screen.getByRole('button', { name: 'Hide panel' })).toBeInTheDocument()
  })

  it('should explain hour granularity in a tooltip beside the date picker', async () => {
    renderWithStore()
    await waitForPageLoad()

    fireEvent.mouseOver(screen.getByRole('button', { name: 'Date of interest information' }))
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      'Hour granularity is available for Weather, FFMC, ISI and FWI layers on Actual dates.'
    )
  })

  it('should only enable the hour dropdown when granularity is hourly', async () => {
    renderWithStore()
    await waitForPageLoad()
    const hourDropdown = screen.getByRole('combobox', { name: /Hour/ })
    expect(hourDropdown).toHaveAttribute('aria-disabled', 'true')

    // clicking the selected granularity again should not clear it
    fireEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(hourDropdown).toHaveAttribute('aria-disabled', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Hour' }))
    expect(hourDropdown).not.toHaveAttribute('aria-disabled')
    fireEvent.mouseDown(hourDropdown)
    fireEvent.click(screen.getByRole('option', { name: '13:00' }))
    expect(hourDropdown).toHaveTextContent('13:00')

    fireEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(hourDropdown).toHaveAttribute('aria-disabled', 'true')
    expect(hourDropdown).toHaveTextContent('--:--')
  })

  it('should limit the available layers by source for hourly granularity only', async () => {
    renderWithStore()
    await waitForPageLoad()
    const dropdown = screen.getByTestId('raster-type-dropdown')
    expect(dropdown).toHaveAttribute('data-available-raster-types', 'all')

    fireEvent.click(screen.getByRole('button', { name: 'Hour' }))
    expect(dropdown).toHaveAttribute('data-available-raster-types', HOURLY_RASTER_TYPES.actual.join())

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }))
    fireEvent.click(screen.getByRole('option', { name: 'Forecast' }))
    expect(dropdown).toHaveAttribute('data-available-raster-types', 'fuel')

    fireEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(dropdown).toHaveAttribute('data-available-raster-types', 'all')
  })

  it('should show fuel while the selected layer is unavailable, then restore the selection', async () => {
    renderWithStore()
    await waitForPageLoad()
    const map = screen.getByTestId('sfms-map')

    fireEvent.click(screen.getByRole('button', { name: 'Select DMC' }))
    expect(map).toHaveAttribute('data-raster-type', 'dmc')
    fireEvent.click(screen.getByRole('button', { name: 'Hour' }))
    expect(map).toHaveAttribute('data-raster-type', 'fuel')
    fireEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(map).toHaveAttribute('data-raster-type', 'dmc')
  })

  it('should keep a selected layer that is available hourly', async () => {
    renderWithStore()
    await waitForPageLoad()

    fireEvent.click(screen.getByRole('button', { name: 'Select FFMC' }))
    fireEvent.click(screen.getByRole('button', { name: 'Hour' }))
    expect(screen.getByTestId('sfms-map')).toHaveAttribute('data-raster-type', 'ffmc')
  })

  it('should only pass the selected hour to the map for hourly granularity', async () => {
    renderWithStore()
    await waitForPageLoad()
    const map = screen.getByTestId('sfms-map')

    expect(map).toHaveAttribute('data-granularity', 'daily')
    fireEvent.click(screen.getByRole('button', { name: 'Hour' }))
    expect(map).toHaveAttribute('data-granularity', 'hourly')
    fireEvent.mouseDown(screen.getByRole('combobox', { name: /Hour/ }))
    fireEvent.click(screen.getByRole('option', { name: '13:00' }))
    expect(map).toHaveAttribute('data-hour', '13')

    fireEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(map).toHaveAttribute('data-granularity', 'daily')
    expect(map).toHaveAttribute('data-hour', 'null')
  })
})
