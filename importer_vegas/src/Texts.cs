using System.Collections.Generic;

namespace DowPImporter
{
    /// <summary>Los textos del panel: español -> { inglés, portugués }. El que falte se queda en español.</summary>
    public static class Texts
    {
        private static readonly string Language = PanelConfig.Language();

        public static string T(string text, params object[] values)
        {
            string found = !Language.StartsWith("es") && All.TryGetValue(text, out string[] other) ? other[Language.StartsWith("pt") ? 1 : 0] : text;
            return values.Length == 0 ? found : string.Format(found, values);
        }

        private static readonly Dictionary<string, string[]> All = new Dictionary<string, string[]>
        {
            ["Ajustes"] = new[] { "Settings", "Configurações" },
            ["Volver"] = new[] { "Back", "Voltar" },
            ["Importa la imagen o los archivos que copiaste (Ctrl+V)"] = new[] { "Import the image or files you copied (Ctrl+V)", "Importa a imagem ou os arquivos que você copiou (Ctrl+V)" },
            ["Enviar selección a DowP"] = new[] { "Send the selection to DowP", "Enviar a seleção ao DowP" },
            ["Enviar selección a DowP (lo abre)"] = new[] { "Send selection to DowP (opens it)", "Enviar seleção ao DowP (abre-o)" },
            ["Clic derecho: ver DowP"] = new[] { "Right-click: show DowP", "Clique direito: ver o DowP" },
            ["Abrir DowP"] = new[] { "Open DowP", "Abrir o DowP" },
            ["Añadir a la línea de tiempo activa"] = new[] { "Add to the active timeline", "Adicionar à linha do tempo ativa" },
            ["Añadir también las imágenes a la línea de tiempo"] = new[] { "Also add images to the timeline", "Adicionar também as imagens à linha do tempo" },
            ["Imágenes pegadas"] = new[] { "Pasted images", "Imagens coladas" },
            ["Junto al proyecto"] = new[] { "Next to the project", "Junto ao projeto" },
            ["Siempre en esta carpeta"] = new[] { "Always in this folder", "Sempre nesta pasta" },
            ["Elegir…"] = new[] { "Choose…", "Escolher…" },
            ["Pegar en la línea de tiempo"] = new[] { "Paste onto the timeline", "Colar na linha do tempo" },
            ["Al importar"] = new[] { "When importing", "Ao importar" },
            ["Carpeta en el proyecto"] = new[] { "Folder in the project", "Pasta no projeto" },
            ["Conexión"] = new[] { "Connection", "Conexão" },
            ["Vincular al abrir el panel"] = new[] { "Link when the panel opens", "Vincular ao abrir o painel" },
            ["Si no hay otro editor vinculado"] = new[] { "If no other editor is linked", "Se não houver outro editor vinculado" },
            ["Detectar"] = new[] { "Detect", "Detectar" },
            ["Buscar…"] = new[] { "Browse…", "Procurar…" },
            ["En la carpeta «{0}»"] = new[] { "In the “{0}” folder", "Na pasta “{0}”" },
            ["No se ha encontrado DowP"] = new[] { "DowP was not found", "O DowP não foi encontrado" },
            ["No está en las carpetas habituales"] = new[] { "It is not in the usual folders", "Não está nas pastas habituais" },
            ["Dónde guardar las imágenes pegadas"] = new[] { "Where to save pasted images", "Onde salvar as imagens coladas" },
            ["Pegados"] = new[] { "Pasted", "Colados" },
            ["Pegado"] = new[] { "Pasted", "Colado" },
            ["No hay ninguna imagen ni archivo copiado"] = new[] { "There is no copied image or file", "Não há nenhuma imagem nem arquivo copiado" },
            ["Lo copiado no es un video, audio o imagen"] = new[] { "What you copied is not a video, audio or image", "O que você copiou não é um vídeo, áudio ou imagem" },
            ["Pegado. El proyecto aún no está guardado: la imagen está en {0}"] = new[] { "Pasted. The project is not saved yet: the image is in {0}", "Colado. O projeto ainda não foi salvo: a imagem está em {0}" },
            ["No se pudo pegar: {0}"] = new[] { "Could not paste: {0}", "Não foi possível colar: {0}" },
            ["Vinculado con DowP"] = new[] { "Linked with DowP", "Vinculado ao DowP" },
            ["Vinculado con {0}"] = new[] { "Linked with {0}", "Vinculado ao {0}" },
            ["Sin vincular"] = new[] { "Not linked", "Sem vínculo" },
            ["DowP está cerrado"] = new[] { "DowP is closed", "O DowP está fechado" },
            ["Vincular con DowP"] = new[] { "Link with DowP", "Vincular ao DowP" },
            ["Traer el vínculo a este editor"] = new[] { "Bring the link to this editor", "Trazer o vínculo para este editor" },
            ["Vinculado: pulsa para desvincular"] = new[] { "Linked: click to unlink", "Vinculado: clique para desvincular" },
            ["No se pudo importar: {0}"] = new[] { "Could not import: {0}", "Não foi possível importar: {0}" },
            ["Selecciona {0}"] = new[] { "Select {0}", "Selecione {0}" },
            ["No se pudieron guardar los ajustes."] = new[] { "Could not save the settings.", "Não foi possível salvar as configurações." },
            ["Indica en Ajustes dónde está DowP."] = new[] { "Set where DowP is in Settings.", "Indique em Configurações onde está o DowP." },
            ["No se pudo abrir DowP ({0}). Revisa su ruta en Ajustes."] = new[] { "Could not open DowP ({0}). Check its path in Settings.", "Não foi possível abrir o DowP ({0}). Verifique o caminho em Configurações." },
            ["DowP tarda demasiado en abrir. Revisa su ruta en Ajustes."] = new[] { "DowP is taking too long to open. Check its path in Settings.", "O DowP está demorando demais para abrir. Verifique o caminho em Configurações." },
            ["No se pudo enviar nada: {0}"] = new[] { "Nothing could be sent: {0}", "Não foi possível enviar nada: {0}" },
            ["DowP no podrá enviar nada aquí: otro programa usa el puerto {0}."] = new[] { "DowP will not be able to send anything here: another program uses port {0}.", "O DowP não poderá enviar nada para cá: outro programa usa a porta {0}." },
            ["VEGAS no reconoce el formato de este archivo."] = new[] { "VEGAS does not recognize this file's format.", "O VEGAS não reconhece o formato deste arquivo." },
            ["No hay nada seleccionado en la línea de tiempo."] = new[] { "Nothing is selected in the timeline.", "Não há nada selecionado na linha do tempo." },
            ["El panel es de otra versión que DowP. Reinstálalo en DowP, en Ajustes > Integraciones."] = new[] { "The panel version differs from DowP's. Reinstall it in DowP, in Settings > Integrations.", "A versão do painel é diferente da do DowP. Reinstale-o no DowP, em Configurações > Integrações." },
        };
    }
}
