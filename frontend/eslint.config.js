import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

// ---------------------------------------------------------------------------------------------
// Guarda del contrato temporal (master spec, sección 6). Las reglas son SINTÁCTICAS: ESLint no
// conoce los tipos (no hay linting con tipos en este proyecto), así que no distingue un texto de
// un número ni un Date.
//
// ¿Por qué se prohíbe CUALQUIER `new Date(valor)` y no solo el de texto? Es intencional:
//  - `new Date(texto)` y `new Date(año, mes, día, …)` leen la hora LOCAL del navegador; son el
//    defecto que se quiere impedir. `new Date(epochMs)` y la copia `new Date(otroDate)` no
//    dependen de la zona, pero sintácticamente son idénticos a `new Date(order.created_at)`.
//  - Fuera del helper y de las pruebas, hoy no hay ningún uso de estas APIs en `src`, así que
//    la prohibición no cuesta nada.
//  - Si algún día hace falta un epoch en milisegundos, la salida es explícita y revisable:
//    `// eslint-disable-next-line no-restricted-syntax -- epoch en ms, no depende de la zona`.
//  - Se descartó una lista de formas «seguras» (`new Date(Date.now())`, literales numéricos): más
//    complejidad para permitir casos que nadie usa.
// Por la misma razón se prohíbe `toLocaleString()` aunque también exista en números: para formatear
// números usa Intl.NumberFormat (no restringido).
//
// Límites conocidos: no detecta `new window.Date(x)`, un alias de Date ni `const { DateTimeFormat }
// = Intl`; tampoco los getters locales de Date (getHours, getDate, getTimezoneOffset…). Que
// timeZone esté presente en las opciones no garantiza su valor; las pruebas de componentes y la
// matriz de zonas cubren lo que la sintaxis no puede ver.
// ---------------------------------------------------------------------------------------------
const HELPER = "'@/lib/utcDate'"
const DATE_FROM_VALUE = {
  selector: "NewExpression[callee.name='Date'][arguments.length>0]",
  message: `No construyas fechas con new Date(valor): usa parseApiInstant / formatApiDateTime / formatApiDate de ${HELPER} (master spec, sección 6). Si es un epoch en milisegundos (no depende de la zona), justifícalo con // eslint-disable-next-line no-restricted-syntax -- <motivo>.`,
}
const DATE_PARSE = {
  selector: "CallExpression[callee.object.name='Date'][callee.property.name='parse']",
  message: `No uses Date.parse(texto): usa parseApiInstant de ${HELPER} (master spec, sección 6).`,
}
const LOCALE_METHODS = {
  selector:
    'CallExpression[callee.property.name=/^(toLocaleDateString|toLocaleTimeString|toLocaleString)$/]',
  message: `toLocaleDateString/toLocaleTimeString/toLocaleString usan la zona y el idioma implícitos del navegador: usa formatApiDateTime / formatApiDate de ${HELPER} (America/Bogota). Para números, Intl.NumberFormat.`,
}
const HAS_TIME_ZONE_OPTION =
  ":not(:has(:matches(Property[key.name='timeZone'], Property[key.value='timeZone'])))"
const INTL_DATETIMEFORMAT_NEW_WITHOUT_ZONE = {
  selector: `NewExpression[callee.object.name='Intl'][callee.property.name='DateTimeFormat']${HAS_TIME_ZONE_OPTION}`,
  message: `new Intl.DateTimeFormat(...) debe declarar la zona en un literal de opciones ({ timeZone: '…' }): sin ella usa la zona local del navegador. Para presentar timestamps usa ${HELPER}.`,
}
const INTL_DATETIMEFORMAT_CALL_WITHOUT_ZONE = {
  selector: `CallExpression[callee.object.name='Intl'][callee.property.name='DateTimeFormat']${HAS_TIME_ZONE_OPTION}`,
  message: `Intl.DateTimeFormat(...) debe declarar la zona en un literal de opciones ({ timeZone: '…' }): sin ella usa la zona local del navegador. Para presentar timestamps usa ${HELPER}.`,
}

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
    },
  },
  {
    // Master spec, sección 6: los timestamps de la API se interpretan como UTC y se presentan en
    // America/Bogota SOLO a través de @/lib/utcDate. Todas las APIs de fecha cuya zona o idioma
    // es implícito (la del navegador) están prohibidas en `src`; ver las constantes de arriba.
    files: ['src/**/*.{ts,tsx}'],
    rules: {
      'no-restricted-syntax': [
        'error',
        DATE_FROM_VALUE,
        DATE_PARSE,
        LOCALE_METHODS,
        INTL_DATETIMEFORMAT_NEW_WITHOUT_ZONE,
        INTL_DATETIMEFORMAT_CALL_WITHOUT_ZONE,
      ],
    },
  },
  {
    // El helper central es el único lugar donde se construye una fecha a partir de un valor. Aun
    // así sigue sujeto al resto de la guarda: su Intl.DateTimeFormat debe declarar timeZone.
    files: ['src/lib/utcDate.ts'],
    rules: {
      'no-restricted-syntax': [
        'error',
        DATE_PARSE,
        LOCALE_METHODS,
        INTL_DATETIMEFORMAT_NEW_WITHOUT_ZONE,
        INTL_DATETIMEFORMAT_CALL_WITHOUT_ZONE,
      ],
    },
  },
  {
    // Las pruebas necesitan new Date(...) e Intl.DateTimeFormat().resolvedOptions() para fijar y
    // comprobar la zona de ejecución.
    files: ['src/**/*.test.{ts,tsx}', 'src/test/**'],
    rules: {
      'no-restricted-syntax': 'off',
    },
  },
])
