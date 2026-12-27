using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;

namespace DowPImporter
{
    /// <summary>Los ajustes del panel. El archivo es el mismo que usan Premiere, After Effects y Photoshop
    /// (extendscript.js, getConfigFilePath): lo que se cambia en uno vale para todos.</summary>
    public static class PanelConfig
    {
        private static readonly string Base = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
        private static readonly string FilePath = Path.Combine(Base, "DowP_Importer", "config.json");

        private static Dictionary<string, object> Read(string path)
        {
            try
            {
                return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8))
                       ?? new Dictionary<string, object>();
            }
            catch { return new Dictionary<string, object>(); }
        }

        public static string Text(string key, string usual = "")
        {
            return Read(FilePath).TryGetValue(key, out object value) && value is string s && s != "" ? s : usual;
        }

        public static bool Flag(string key, bool usual)
        {
            return Read(FilePath).TryGetValue(key, out object value) && value is bool b ? b : usual;
        }

        public static bool Save(string key, object value)
        {
            try
            {
                var all = Read(FilePath);
                all[key] = value;
                Directory.CreateDirectory(Path.GetDirectoryName(FilePath));
                File.WriteAllText(FilePath, new JavaScriptSerializer().Serialize(all), new UTF8Encoding(false));
                return true;
            }
            catch (Exception ex)
            {
                DowPImporterModule.Log("PanelConfig.Save: " + ex.Message);
                return false;
            }
        }

        /// <summary>El idioma de DowP.</summary>
        public static string Language()
        {
            return Read(Path.Combine(Base, "DowP2", "config.json")).TryGetValue("language", out object value) && value is string s ? s : "es";
        }
    }
}
