import type { DataGridProProps } from '@mui/x-data-grid-pro'
import { configureStore } from '@reduxjs/toolkit'
import { act, render, screen, within } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { fetchWeatherIndeterminates, WeatherDeterminate, type WeatherIndeterminate } from '@wps/api/moreCast2API'
import {
  getStationGroups,
  getStationGroupsMembers,
  type StationGroup,
  type StationGroupMember
} from '@wps/api/stationAPI'
import rootReducer from 'app/rootReducer'
import { DateTime } from 'luxon'
import { Provider } from 'react-redux'
import { describe, vi } from 'vitest'
import MoreCast2Page from '../pages/MoreCast2Page'
import * as morecastUtil from '../util'

vi.mock('@wps/api/stationAPI', async importOriginal => ({
  ...(await importOriginal<typeof import('@wps/api/stationAPI')>()),
  getStationGroups: vi.fn(),
  getStationGroupsMembers: vi.fn()
}))
vi.mock('@wps/api/moreCast2API', async importOriginal => ({
  ...(await importOriginal<typeof import('@wps/api/moreCast2API')>()),
  fetchWeatherIndeterminates: vi.fn()
}))
vi.mock('@mui/x-data-grid-pro', async importOriginal => {
  const actual = await importOriginal<typeof import('@mui/x-data-grid-pro')>()
  return {
    ...actual,
    DataGridPro: (props: DataGridProProps) => <actual.DataGridPro {...props} disableVirtualization />
  }
})

const group: StationGroup = {
  id: '1',
  display_label: 'Comparison group',
  group_description: null,
  group_owner_user_id: 'forecaster',
  group_owner_user_guid: '1'
}
const stations: StationGroupMember[] = ['Alpha station', 'Beta station'].map((name, index) => ({
  id: String(index + 1),
  station_code: index + 1,
  display_label: name,
  elevation: 900 + index * 300,
  station_status: 'ACTIVE',
  fire_centre: { id: '1', display_label: 'Centre' },
  fire_zone: { id: '1', display_label: 'Zone', fire_centre: '1' }
}))
const forecastDate = DateTime.utc().plus({ days: 1 }).startOf('day').set({ hour: 20 })
const predictions: WeatherIndeterminate[] = stations.map(station => ({
  id: String(station.station_code),
  station_code: station.station_code,
  station_name: station.display_label,
  determinate: WeatherDeterminate.HRDPS,
  utc_timestamp: forecastDate.toISO()!,
  prediction_run_timestamp: forecastDate.minus({ days: 1 }).startOf('day').toISO()!,
  model_elevation: station.station_code === 1 ? 850.4 : 1000,
  latitude: 50,
  longitude: -120,
  temperature: 20,
  relative_humidity: 40,
  precipitation: 0,
  wind_direction: 180,
  wind_speed: 10,
  grass_curing: 60,
  fine_fuel_moisture_code: null,
  duff_moisture_code: null,
  drought_code: null,
  initial_spread_index: null,
  build_up_index: null,
  fire_weather_index: null,
  danger_rating: null
}))

const renderPage = async () => {
  vi.mocked(getStationGroups).mockResolvedValue([group])
  vi.mocked(getStationGroupsMembers).mockResolvedValue(stations)
  vi.mocked(fetchWeatherIndeterminates).mockResolvedValue({
    actuals: [],
    grassCuring: [],
    predictions,
    forecasts: predictions.map(row => ({ ...row, determinate: WeatherDeterminate.FORECAST, temperature: null }))
  })
  const store = configureStore({ reducer: rootReducer })
  const result = render(
    <Provider store={store}>
      <MoreCast2Page />
    </Provider>
  )
  await userEvent.click(await screen.findByRole('combobox'))
  await userEvent.click(await screen.findByRole('option', { name: 'Comparison group' }))
  await screen.findByRole('button', { name: 'Station metadata for Alpha station' })
  await userEvent.click(
    within(screen.getByTestId('morecast2-station-panel')).getByText('Beta station', { exact: true })
  )
  await screen.findByRole('button', { name: 'Station metadata for Beta station' })
  return { store, ...result }
}

describe('Morecast sidebar', { timeout: 15000 }, () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
    // keep this fixture to one day because virtualization is disabled
    const date = DateTime.fromObject({
      year: forecastDate.year,
      month: forecastDate.month,
      day: forecastDate.day
    }).toJSDate()
    vi.spyOn(morecastUtil, 'getDefaultDateRange').mockReturnValue({ startDate: date, endDate: date })
  })
  afterEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('hides and restores the station selector with keyboard controls', async () => {
    const { store } = await renderPage()
    const selector = screen.getByTestId('morecast2-station-panel')
    const stationList = within(selector).getByTestId('station-items')
    stationList.scrollTop = 40
    const selected = store.getState().selectedStations
    const hide = screen.getByRole('button', { name: 'Hide side panel' })
    act(() => hide.focus())
    await userEvent.keyboard('{Enter}')
    expect(selector).not.toBeVisible()
    const show = screen.getByRole('button', { name: 'Show side panel' })
    expect(show).toBe(hide)
    expect(show).toHaveFocus()
    expect(show).toHaveAttribute('aria-expanded', 'false')
    await userEvent.keyboard(' ')
    expect(selector).toBeVisible()
    expect(stationList.scrollTop).toBe(40)
    expect(store.getState().selectedStations).toBe(selected)
    await userEvent.click(hide)
    expect(selector).not.toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Show side panel' }))
    expect(selector).toBeVisible()
    await userEvent.click(screen.getByTestId('summary-tab-button-unselected'))
    expect(selector).toBeVisible()
  })
})
