"""Help and guided menu, in Spanish. Every option runs the csw command that does it."""
import subprocess

HELP = """csw — todas tus cuentas y sus modelos en Claude Code

CADA DÍA
  claude                         Abrir Claude Code, como siempre. Dentro, /model cambia al modelo
                                 de cualquiera de tus cuentas sin salir de la conversación
  csw run codex [opciones]       Abrir una sesión que arranca con esa cuenta, sin tocar las demás;
                                 las opciones son las de Claude: csw run codex --chrome --resume
  csw open [nombre]              Abrir cualquier sesión, de cualquier carpeta
  csw open gato --with codex     Seguir esa sesión con otra cuenta
  csw list                       Tus cuentas, numeradas
  csw 2                          Que las sesiones nuevas arranquen con la cuenta 2 (o csw codex)

REPARTIR EL TRABAJO
  /delegar                       Dentro de Claude: ese modelo dirige y otra cuenta programa
  csw delegate <cuenta> [tarea]  Un cambio de código hecho por otra cuenta, sin contexto
  csw orchestrate [encargo]      GPT-6.3 Astra dirige durante horas en Codex y programan las demás;
                                 --continue retoma el último

CUENTAS
  csw add <proveedor> <nombre>   claude, codex, deepseek, glm, orcarouter o cursor
  csw login <cuenta>             Renovar su login
  csw models <cuenta>            Sus modelos (--refresh: preguntar otra vez al proveedor)
  csw model <cuenta> [modelo]    Con cuál arranca
  csw rename <cuenta> <nombre>   Cambiarle el nombre
  csw remove <cuenta>            Retirarla; csw restore <copia> la recupera

SI ALGO FALLA
  csw doctor                     Qué le falta a cada cuenta y cómo arreglarlo
  csw router restart             Reiniciar el enrutador, el servicio que reparte los modelos
  csw router off                 Apagarlo: Claude Code normal, solo con los modelos de Claude (on: volver)
"""


def choose(title, options):
    """The value of one of the (label, value) options, or None."""
    while True:
        print("\n" + title)
        for number, (label, _) in enumerate(options, 1):
            print(f"  {number}. {label}")
        answer = input("Número (vacío = salir): ").strip()
        if answer in ("", "0"):
            return None
        if answer.isdecimal() and int(answer) <= len(options):
            return options[int(answer) - 1][1]
        print("Elige un número de la lista.")


def choose_account(api, kinds=None):
    options = [(f"{api.profile_label(path)} · {api.starting_model(path)}", api.profile_label(path))
               for path in api.profiles() if not kinds or api.provider(path) in kinds]
    return choose("¿Qué cuenta?", options) if options else print("No hay ninguna cuenta así.")


def pick_model(api, path, rows):
    """A model by its number or its id; any other text filters the list, which may have hundreds."""
    shown = rows
    while True:
        print(f"\n{api.profile_label(path)} arranca con {api.starting_model(path)}")
        for number, row in enumerate(shown[:30], 1):
            print(f"{number:>3}. {api.model_id(row):<44} {row['label']} · contexto {api.window_label(row)}")
        if len(shown) > 30:
            print(f"     … y {len(shown) - 30} más: escribe parte del nombre para buscar")
        answer = input("Número o parte del nombre (vacío = cancelar): ").strip()
        if not answer:
            return None
        if answer.isdecimal() and 1 <= int(answer) <= len(shown[:30]):
            return shown[int(answer) - 1]["model"]
        if any(row["model"] == api.bare_model(answer) for row in rows):
            return answer
        shown = [row for row in rows if answer.casefold() in f"{row['model']} {row['label']}".casefold()] or rows
        if shown is rows:
            print("Ninguno coincide.")


def add(api):
    backend = choose("¿De qué proveedor?", [("Claude (suscripción)", "claude"), ("ChatGPT, con Codex (suscripción)", "codex"),
                                            ("DeepSeek (clave API)", "deepseek"), ("GLM (clave API)", "glm"),
                                            ("OrcaRouter (clave API)", "orcarouter"), ("Cursor (suscripción)", "cursor")])
    name = backend and input("Nombre corto para reconocerla, como trabajo (vacío = cancelar): ").strip()
    if name:
        api.main(["add", backend, name])


def remove(api):
    account = choose_account(api)
    if account and input(f"¿Retirar {account}? Queda una copia para recuperarla [s/N]: ").strip().lower() in ("s", "si", "sí"):
        api.main(["remove", account])


def restore(api):
    copies = [(f"{api.load_json(path).get('label')} · {path.parent.name}", path.parent.name)
              for path in sorted((api.ROOT / "removed-accounts").glob("*/metadata.json")) if (path.parent / "profile.json").is_file()]
    copy = choose("¿Cuál recuperas?", copies) if copies else print("No hay ninguna cuenta retirada.")
    if copy:
        api.main(["restore", copy])


def on_account(command, kinds=None):
    def run(api):
        account = choose_account(api, kinds)
        if account:
            api.main([*command, account])
    return run


def home(api):
    api.show_list()
    options = [
        ("Abrir una sesión, de cualquier carpeta", lambda api: api.main(["open"])),
        ("Elegir con qué cuenta arrancan las sesiones nuevas", on_account([])),
        ("Elegir el modelo con el que arranca una cuenta", on_account(["model"], [k for k in api.PROVIDERS if k != "Claude"])),
        ("Añadir una cuenta", add),
        ("Renovar el login de una cuenta", on_account(["login"], ["Claude", "Codex", "Cursor"])),
        ("Retirar una cuenta", remove),
        ("Recuperar una cuenta retirada", restore),
        ("Comprobar que todo está bien", lambda api: api.main(["doctor"])),
        ("Ver todas las órdenes", lambda api: print(HELP)),
    ]
    while True:
        action = choose("¿QUÉ QUIERES HACER?", options)
        if action is None:
            return 0
        try:
            action(api)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"csw: {error}")
