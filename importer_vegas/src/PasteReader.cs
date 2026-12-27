using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace DowPImporter
{
    /// <summary>Lo copiado, convertido en archivos: los medios copiados en el Explorador, o la imagen copiada en
    /// un navegador o con una captura, guardada como PNG. Se llama desde el hilo de la interfaz.</summary>
    public class PasteReader
    {
        private static readonly HashSet<string> Media = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg", ".opus", ".aif", ".aiff", ".wma", ".mp4", ".mkv", ".webm", ".mov", ".avi",
            ".wmv", ".m4v", ".mpg", ".mpeg", ".mts", ".m2ts", ".mxf", ".3gp", ".ts", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff",
            ".webp", ".avif", ".heic", ".heif", ".psd", ".tga", ".exr", ".dpx"
        };

        public List<string> Files { get; } = new List<string>();
        public bool SavedImage { get; private set; }
        public string Problem { get; private set; }

        public static PasteReader Read(string folder)
        {
            var result = new PasteReader();
            IDataObject data = Clipboard.GetDataObject();
            if (data != null && data.GetDataPresent(DataFormats.FileDrop))
            {
                foreach (string path in (string[])data.GetData(DataFormats.FileDrop))
                {
                    if (Media.Contains(Path.GetExtension(path)) && File.Exists(path)) result.Files.Add(Keep(path, folder));
                }
                if (result.Files.Count == 0) result.Problem = Texts.T("Lo copiado no es un video, audio o imagen");
                return result;
            }

            var png = data?.GetData("PNG") as MemoryStream; // la que conserva la transparencia
            using (Image image = png == null ? Clipboard.GetImage() : null)
            {
                if (png == null && image == null)
                {
                    result.Problem = Texts.T("No hay ninguna imagen ni archivo copiado");
                    return result;
                }
                Directory.CreateDirectory(folder);
                string to = FreeName(folder, Texts.T("Pegado") + DateTime.Now.ToString(" yyyy-MM-dd HH.mm.ss") + ".png");
                if (png != null) File.WriteAllBytes(to, png.ToArray());
                else image.Save(to, ImageFormat.Png);
                result.Files.Add(to);
                result.SavedImage = true;
            }
            return result;
        }

        /// <summary>Un archivo copiado desde una carpeta temporal desaparecería del proyecto: se queda una copia.</summary>
        private static string Keep(string path, string folder)
        {
            if (!path.StartsWith(Path.GetTempPath(), StringComparison.OrdinalIgnoreCase)) return path;
            Directory.CreateDirectory(folder);
            string to = FreeName(folder, Path.GetFileName(path));
            File.Copy(path, to);
            return to;
        }

        private static string FreeName(string folder, string name)
        {
            string path = Path.Combine(folder, name);
            for (int i = 2; File.Exists(path); i++)
                path = Path.Combine(folder, $"{Path.GetFileNameWithoutExtension(name)} {i}{Path.GetExtension(name)}");
            return path;
        }
    }
}
