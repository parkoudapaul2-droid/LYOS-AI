# LYOS-AI

Serveur MCP local qui permet à Claude de piloter Blender pour créer des modèles 3D, les éclairer et les exporter. Après le rendu, une vision OpenAI critique automatiquement l'aperçu par rapport à la description, puis renvoie des pistes d'amélioration à Claude. Les matériaux utilisent des shaders PBR et des détails procéduraux ; Blender produit une scène `.blend`, un aperçu PNG et un fichier `.glb`.

## Prérequis

- Python 3.10 ou supérieur
- Blender 4.0 ou supérieur, installé localement
- Claude Desktop ou un autre client compatible avec les serveurs MCP sur stdio
- Une clé API OpenAI pour activer la critique visuelle

Le serveur Python n'a pas de dépendance externe. Il lance Blender en mode arrière-plan pour chaque génération. Sans `OPENAI_API_KEY`, la génération fonctionne mais la critique est explicitement indiquée comme ignorée.

## Installation

Clonez le dépôt, puis ajoutez le serveur à la configuration MCP de Claude Desktop. Sur macOS, le fichier de configuration est `~/Library/Application Support/Claude/claude_desktop_config.json` ; sous Windows, `%APPDATA%\Claude\claude_desktop_config.json`.

Sous Linux, ce fichier se trouve généralement dans `~/.config/Claude/claude_desktop_config.json`.

```json
{
  "mcpServers": {
    "lyos-3d": {
      "command": "python3",
      "args": ["/chemin/vers/LYOS-AI/server.py"],
      "env": {
        "BLENDER_PATH": "/chemin/vers/blender",
        "OPENAI_API_KEY": "votre-cle-api"
      }
    }
  }
}
```

Remplacez `votre-cle-api` par votre clé dans la configuration locale de Claude Desktop ; ne la publiez pas et ne l'ajoutez jamais au dépôt. La clé partagée précédemment dans le chat doit être révoquée si elle était valide. `OPENAI_MODEL` permet de remplacer le modèle de vision utilisé (par défaut `gpt-4.1-mini`).

Sous Windows, utilisez le chemin de `blender.exe` et remplacez `python3` par `python`. `BLENDER_PATH` est facultatif si la commande `blender` est disponible dans le `PATH`. Redémarrez Claude Desktop après avoir enregistré la configuration.

Les fichiers générés sont placés dans `generated/` à côté du serveur. Pour changer de dossier de sortie, définissez `LYOS_OUTPUT_DIR`.

## Utilisation

Dans Claude, demandez par exemple : « Crée un vase en céramique bleue, avec un corps arrondi, un col étroit et une base, puis rends-le avec un éclairage studio. » Claude dispose de l'outil MCP `create_model` et peut composer l'objet à partir de formes (cube, sphère, cylindre, cône, tore, Suzanne et plan), puis régler leur position, leurs dimensions et leur matériau. Il reçoit ensuite une critique OpenAI de l'image rendue et peut modifier la scène en fonction des recommandations, puis la soumettre à une nouvelle critique.

Chaque génération fournit :

- `generated/<nom>.blend` : scène Blender éditable ;
- `generated/<nom>.glb` : modèle 3D portable ;
- `generated/<nom>.png` : aperçu rendu avec Cycles.

L'aperçu et la description sont transmis à l'API OpenAI pour cette analyse visuelle. Le service évalue uniquement l'image rendue, pas la topologie 3D cachée.

Les formes sont une base de modélisation procédurale, pas un système de reconstruction automatique de maillages détaillés. Pour un résultat convaincant, décrivez les pièces, les proportions, les matériaux, les textures et l'éclairage souhaités ; Claude les traduit en géométrie et shaders Blender.

## Lancer le serveur manuellement

```bash
BLENDER_PATH=/chemin/vers/blender python3 server.py
```

Le serveur utilise le transport MCP stdio : ne redirigez pas sa sortie standard vers un terminal ou un fichier de journal.
