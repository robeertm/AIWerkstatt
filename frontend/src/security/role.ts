import { createContext, useContext } from 'react'

/** Read-only guests: every write control hides when this is true (the server refuses the writes anyway). */
export const GuestContext = createContext(false)
export const useGuest = (): boolean => useContext(GuestContext)
