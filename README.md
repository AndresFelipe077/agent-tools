# agent-tools

Herramientas para que un agente de IA (Claude Code, Codex, Cursor…) controle los programas que uso a diario. Cada herramienta vive en su carpeta, con su propio `README.md` y se instala por separado.

| Herramienta | Qué controla | Tipo |
|---|---|---|
| [obs-control](obs-control/) | OBS Studio en directo (grabar, escenas, audio, fuentes, lienzo) y exportar/importar toda la configuración entre Linux, Windows y macOS | CLI (Python) |

## Instalar una herramienta

```bash
pip install "git+https://github.com/AndresFelipe077/agent-tools.git#subdirectory=obs-control"
```

O, desde una copia local:

```bash
git clone git@github.com:AndresFelipe077/agent-tools.git
pip install -e agent-tools/obs-control
```

## Añadir una herramienta nueva

1. Crea una carpeta `nombre-herramienta/` con su `README.md` y su `pyproject.toml` (o `package.json`).
2. Añádela a la tabla de arriba.
3. Si es un servidor MCP, documenta en su README cómo registrarlo, por ejemplo:
   `claude mcp add nombre -- comando`.

## Licencia

MIT, salvo que la carpeta de una herramienta diga otra cosa.
