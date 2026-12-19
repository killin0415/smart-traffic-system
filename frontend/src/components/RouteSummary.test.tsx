import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useAppStore } from '../store'
import { baseline, route } from '../test/queueFixtures'
import RouteSummary from './RouteSummary'

it.each([[0.1, 1], [1.49, 1], [1.50, 2]])('states included delay %s only for the selected route', (delay, display) => {
  useAppStore.getState().setCurrentRoute({
    routes: [route(), route({ queueDelayMin: delay })], queueBaseline: baseline(),
  })
  render(<RouteSummary />)
  expect(screen.queryByText(/含路口回堵/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '路線 2' }))
  expect(screen.getByText('含路口回堵 +' + display + ' 分鐘')).toBeInTheDocument()
  expect(screen.getByText('8 分鐘')).toBeInTheDocument()
})

it.each([0, undefined])('omits the label when queueDelayMin=%s', (delay) => {
  useAppStore.getState().setCurrentRoute({ routes: [route({ queueDelayMin: delay })] })
  render(<RouteSummary />)
  expect(screen.queryByText(/含路口回堵/)).toBeNull()
})
