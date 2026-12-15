import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// Sin `globals`, React Testing Library no limpia el DOM por sí sola entre pruebas.
afterEach(() => {
  cleanup()
})
