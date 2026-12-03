"""English / Español switch for the participant kiosk.

The choice lives in the kiosk browser's session for one person's visit. It goes
back to English when the visit ends: when they finish, when the kiosk times out
and returns home, or after the home screen sits idle in Spanish.

Spanish text is kept here in one place, keyed by the English text on screen.
Anything without a Spanish version (for example tool names in a quiz) shows in
English.
"""

SESSION_KEY = "kiosk_lang"
SPANISH_CODE = "es"

_HELP = "Pide ayuda a un miembro del equipo de Built to Work."

SPANISH = {
    # Switch and shared
    "Continue": "Continuar",
    "CONTINUE": "CONTINUAR",
    "Back to start": "Volver al inicio",
    "Next up": "Sigue",
    "SIMULATOR": "SIMULADOR",
    "Get ready": "Prepárate",
    "Hold up": "Un momento",
    "Please ask a Built to Work team member for help.": _HELP,
    # Idle warning
    "Still there?": "¿Sigues ahí?",
    "Returning to the home screen in": "Volviendo al inicio en",
    "seconds.": "segundos.",
    "Keep Going": "Continuar",
    # Home
    "Already done": "Ya terminaste",
    "You've already completed this assessment.": "Ya completaste esta evaluación.",
    "Let's try that again": "Intentémoslo de nuevo",
    "TEST YOUR SKILLS": "PRUEBA TUS HABILIDADES",
    "SCAN YOUR QR TICKET": "ESCANEA TU BOLETO QR",
    "Hold your ticket in front of the scanner on the kiosk desk below.":
        "Pon tu boleto frente al escáner en el escritorio del kiosco, abajo.",
    "Scanner on the desk below": "Escáner en el escritorio, abajo",
    "Scan your QR ticket": "Escanea tu boleto QR",
    "Don't have a ticket?": "¿No tienes boleto?",
    "Complete our intake form to get started.": "Llena nuestro formulario de registro para empezar.",
    "SIGN UP HERE": "REGÍSTRATE AQUÍ",
    "Checking your ticket…": "Revisando tu boleto…",
    # Ticket messages (from the kiosk view)
    "This kiosk is not ready yet. Please ask a Built to Work staff member for help.":
        "Este kiosco todavía no está listo. " + _HELP,
    "You've already completed this assessment. Please ask a staff member if you need help.":
        "Ya completaste esta evaluación. Pide ayuda a un miembro del equipo si la necesitas.",
    "This ticket is for a different event. Please ask a Built to Work team member for help.":
        "Este boleto es para otro evento. " + _HELP,
    "This ticket has expired. Please ask a Built to Work team member for help.":
        "Este boleto ya venció. " + _HELP,
    "This ticket is no longer active. Please ask a Built to Work team member for help.":
        "Este boleto ya no está activo. " + _HELP,
    "Please try scanning your Built to Work QR ticket again.":
        "Intenta escanear tu boleto QR de Built to Work otra vez.",
    "We couldn't read that ticket. Hold it under the scanner on the desk and try again.":
        "No pudimos leer ese boleto. Ponlo debajo del escáner en el escritorio e intenta otra vez.",
    "This kiosk is not ready yet. Please ask a Built to Work team member for help.":
        "Este kiosco todavía no está listo. " + _HELP,
    "Please ask a Built to Work team member for help before continuing.":
        "Pide ayuda a un miembro del equipo de Built to Work antes de continuar.",
    # Sign-up QR
    "New here?": "¿Primera vez aquí?",
    "Scan this code with your phone camera to fill out the sign-up form. Your ticket will appear on your phone when you finish.":
        "Escanea este código con la cámara de tu teléfono para llenar el formulario. "
        "Tu boleto aparecerá en tu teléfono cuando termines.",
    "Sign-up isn't set up on this kiosk yet. Please ask a Built to Work team member for help.":
        "El registro todavía no está listo en este kiosco. " + _HELP,
    "Back to the start in": "De vuelta al inicio en",
    "seconds…": "segundos…",
    # Station not ready
    "STATION NOT READY": "ESTACIÓN NO LISTA",
    # Instructions
    "HERE’S HOW IT WORKS": "ASÍ FUNCIONA",
    "Choose <strong>2 skill categories</strong> to test.":
        "Elige <strong>2 categorías de habilidades</strong> para la prueba.",
    "You’ll get <strong>15 questions and 45 seconds per category</strong>. Answer as many as you can before time runs out.":
        "Tendrás <strong>15 preguntas y 45 segundos por categoría</strong>. "
        "Contesta todas las que puedas antes de que se acabe el tiempo.",
    "Tap an answer to submit it and move to the next question. You can’t go back or change an answer.":
        "Toca una respuesta para enviarla y pasar a la siguiente pregunta. "
        "No puedes regresar ni cambiar una respuesta.",
    # Pick categories
    "PICK 2 SKILLS": "ELIGE 2 HABILIDADES",
    "Tap the two you're most interested in. You can't change them once you start.":
        "Toca las dos que más te interesan. No podrás cambiarlas una vez que empieces.",
    "Choose exactly two skill categories": "Elige exactamente dos categorías",
    "Pick {n} more.": "Elige {n} más.",
    "Ready! Tap CONTINUE.": "¡Listo! Toca CONTINUAR.",
    # Ready
    "Your categories": "Tus categorías",
    "READY TO TEST YOUR SKILLS?": "¿TODO LISTO PARA LA PRUEBA?",
    "Category {n}": "Categoría {n}",
    "15 questions · 45 seconds": "15 preguntas · 45 segundos",
    "START": "EMPEZAR",
    "Get ready for Category 1.": "Prepárate para la categoría 1.",
    # Question
    "CATEGORY {n} OF 2": "CATEGORÍA {n} DE 2",
    "Category {n} of 2": "Categoría {n} de 2",
    "Question {n} of 15": "Pregunta {n} de 15",
    "GET READY": "PREPÁRATE",
    "GO!": "¡YA!",
    # Results
    "QUIZ COMPLETE": "PRUEBA TERMINADA",
    "Category results": "Resultados por categoría",
    "correct": "correctas",
    "TOTAL: {n} CORRECT": "TOTAL: {n} CORRECTAS",
    "Next up:": "Sigue:",
    "Please head to the Simulator station to continue.": "Ve a la estación del simulador para continuar.",
    "DONE": "LISTO",
    # Duck Hunt hand-off and game
    "Nice work, {name}!": "¡Buen trabajo, {name}!",
    "Nice work!": "¡Buen trabajo!",
    "NEXT UP: DUCK HUNT": "SIGUE: DUCK HUNT",
    "Grab the orange gun on the right of the kiosk, take a few steps back, aim at the screen and pull the trigger.":
        "Toma la pistola naranja a la derecha del kiosco, da unos pasos hacia atrás, "
        "apunta a la pantalla y jala el gatillo.",
    "THE HUNT IS ON": "¡A CAZAR!",
    "SHOOT THE TARGET TO START": "DISPARA AL BLANCO PARA EMPEZAR",
    "Your first trigger pull shows where you're aiming.": "Tu primer disparo muestra hacia dónde apuntas.",
    "SCORE": "PUNTOS",
    "HITS": "ACIERTOS",
    "ACCURACY": "PUNTERÍA",
    "HUNT COMPLETE": "CACERÍA TERMINADA",
    "NICE SHOOTING, {name}!": "¡BUENA PUNTERÍA, {name}!",
    "NICE SHOOTING!": "¡BUENA PUNTERÍA!",
    "NEXT UP": "SIGUE",
    "Put the gun back on the right of the kiosk, then head to the Simulator.":
        "Deja la pistola a la derecha del kiosco y luego ve al simulador.",
    "Back to the start screen in": "De vuelta al inicio en",
    "HOLD UP": "UN MOMENTO",
    "ROUND INTERRUPTED": "RONDA INTERRUMPIDA",
    "HUNT UNAVAILABLE": "CACERÍA NO DISPONIBLE",
    "Your round stopped before it finished. Shoot RESTART to play it again.":
        "Tu ronda se detuvo antes de terminar. Dispara a REINICIAR para jugarla otra vez.",
    "RESTART": "REINICIAR",
    "START SCREEN": "INICIO",
    "TRY SAVING AGAIN": "INTENTAR GUARDAR OTRA VEZ",
    "Saving your results…": "Guardando tus resultados…",
    "SAVING YOUR HUNT": "GUARDANDO TU CACERÍA",
    "Your hunt has ended. Retry saving, or ask a team member for help.":
        "Tu cacería terminó. Intenta guardar otra vez o pide ayuda a un miembro del equipo.",
    "UNABLE TO START": "NO SE PUDO EMPEZAR",
    # Other next-step screens
    "This game is coming soon. A Built to Work team member will show you what's next.":
        "Este juego llegará pronto. Un miembro del equipo de Built to Work te mostrará lo que sigue.",
    "You're ready for the simulator. A Built to Work team member will get you started.":
        "Ya puedes pasar al simulador. Un miembro del equipo de Built to Work te ayudará a empezar.",
    # Quiz content: categories and the standard prompts
    "Auto Mechanic": "Mecánica automotriz",
    "Civil Construction": "Construcción civil",
    "Construction Labor": "Obra de construcción",
    "Electrical": "Electricidad",
    "HVAC": "HVAC (climatización)",
    "Heavy Equipment Technician": "Técnico de equipo pesado",
    "Plumbing": "Plomería",
    "Warehouse": "Almacén",
    "Welding": "Soldadura",
    "Name that tool or part.": "¿Cómo se llama esta herramienta o pieza?",
    "None of these": "Ninguna de estas",
    "None of the above": "Ninguna de las anteriores",
    "All of the above": "Todas las anteriores",
}


def is_spanish(request):
    return getattr(request, "session", None) is not None and request.session.get(SESSION_KEY) == SPANISH_CODE


def translate(text, spanish, **values):
    text = "" if text is None else str(text)
    if spanish:
        text = SPANISH.get(text, SPANISH.get(text.strip(), text))
    return text.format(**values) if values else text


def reset(request):
    request.session.pop(SESSION_KEY, None)
