using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using ScriptPortal.Vegas;

namespace DowPImporter
{
    public class VegasImporterBridge
    {
        private readonly Vegas myVegas;
        private readonly DowPDockableControl myControl;
        private readonly System.Windows.Forms.Control invokeControl;
        private readonly SynchronizationContext mainContext;
        private HttpListener httpListener;
        private Thread listenerThread;
        private bool isRunning;
        private readonly JavaScriptSerializer jsonSerializer = new JavaScriptSerializer();
        private static readonly HttpClient httpClient = new HttpClient { Timeout = TimeSpan.FromSeconds(2.5) };

        public const int VegasPort = 18946;
        public const int DowPPort = 7788;
        public const int PanelVersion = 2;  // la que espera DowP: PANEL_VERSION en vegas_integration_service.py
        private bool firstContact = true;
        private bool checking;
        private string importError;

        public VegasImporterBridge(Vegas vegas, DowPDockableControl control)
        {
            myVegas = vegas;
            myControl = control;
            
            // This control belongs to VEGAS' UI thread once LoadDockView returns.
            // Do not create an unparented WinForms handle: it has no reliable
            // message loop in older VEGAS versions.
            invokeControl = myControl;
            mainContext = SynchronizationContext.Current;

            myControl.SendToDowPRequested += (s, e) => SendSelectionToDowP();
            myControl.ToggleLinkRequested += (s, e) => ToggleLinkDowP();
            myControl.PasteRequested += (s, e) => PasteClipboard();
            myControl.CheckRequested += (s, e) => CheckDowPConnection();
        }

        public void Start()
        {
            DowPImporterModule.Log("VegasImporterBridge.Start called");
            for (int attempt = 1; attempt <= 3; attempt++)
            {
                try
                {
                    httpListener = new HttpListener();
                    httpListener.Prefixes.Add($"http://127.0.0.1:{VegasPort}/");
                    httpListener.Start();
                    isRunning = true;
                    DowPImporterModule.Log($"HttpListener successfully started on port {VegasPort} (attempt {attempt})");
                    break;
                }
                catch (Exception ex)
                {
                    DowPImporterModule.Log($"HttpListener start attempt {attempt} failed: {ex.Message}");
                    try { httpListener?.Close(); } catch { }
                    httpListener = null;
                    if (attempt < 3)
                    {
                        Thread.Sleep(500);
                    }
                }
            }

            if (!isRunning)
            {
                DowPImporterModule.Log("Failed to start HttpListener on port " + VegasPort);
                myControl.SetLog(Texts.T("DowP no podrá enviar nada aquí: otro programa usa el puerto {0}.", VegasPort), DowPDockableControl.Bad, true);
                return;
            }

            listenerThread = new Thread(ListenLoop)
            {
                IsBackground = true,
                Name = "DowPVegasListener"
            };
            listenerThread.Start();
            CheckDowPConnection();
        }

        public void Stop()
        {
            isRunning = false;
            try
            {
                httpListener?.Stop();
                httpListener?.Close();
            }
            catch { }
        }

        private void ListenLoop()
        {
            while (isRunning && httpListener.IsListening)
            {
                try
                {
                    HttpListenerContext context = httpListener.GetContext();
                    ThreadPool.QueueUserWorkItem(ProcessRequest, context);
                }
                catch (HttpListenerException)
                {
                    break;
                }
                catch (Exception ex)
                {
                    DowPImporterModule.Log("ListenLoop: " + ex.Message);
                }
            }
        }

        private void ProcessRequest(object state)
        {
            HttpListenerContext context = (HttpListenerContext)state;
            HttpListenerRequest req = context.Request;
            HttpListenerResponse res = context.Response;

            // Soporte CORS para llamadas locales
            res.Headers.Add("Access-Control-Allow-Origin", "*");
            res.Headers.Add("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
            res.Headers.Add("Access-Control-Allow-Headers", "Content-Type");

            if (req.HttpMethod == "OPTIONS")
            {
                res.StatusCode = 200;
                res.Close();
                return;
            }

            try
            {
                string rawUrl = req.Url.AbsolutePath.ToLowerInvariant();
                string method = req.HttpMethod;

                if (method == "GET" && rawUrl == "/status")
                {
                    var statusObj = new
                    {
                        status = "ok",
                        app = "vegas",
                        hasProject = true, // Removido myVegas.Project != null para evitar crash en thread secundario
                        isLinked = myControl.IsLinked,
                        isConnected = myControl.IsConnected
                    };
                    WriteJsonResponse(res, statusObj, 200);
                    return;
                }

                if (method == "POST" && rawUrl == "/set_linked")
                {
                    string body = ReadRequestBody(req);
                    var payload = jsonSerializer.Deserialize<Dictionary<string, object>>(body);
                    bool linked = false;
                    if (payload != null && payload.ContainsKey("linked"))
                    {
                        linked = Convert.ToBoolean(payload["linked"]);
                    }
                    myControl.SetLinkedState(true, linked);
                    WriteJsonResponse(res, new { success = true, isLinked = linked }, 200);
                    return;
                }

                if (method == "POST" && rawUrl == "/import")
                {
                    string body = ReadRequestBody(req);
                    var payload = jsonSerializer.Deserialize<Dictionary<string, object>>(body);

                    bool addToTimeline = myControl.AddToTimeline;
                    if (payload != null && payload.ContainsKey("addToTimeline"))
                    {
                        addToTimeline = Convert.ToBoolean(payload["addToTimeline"]);
                    }

                    bool importImages = myControl.ImportImages;
                    if (payload != null && payload.ContainsKey("importImages"))
                    {
                        importImages = Convert.ToBoolean(payload["importImages"]);
                    }

                    List<string> files = new List<string>();
                    if (payload != null && payload.ContainsKey("files") && payload["files"] is ArrayList fileList)
                    {
                        foreach (var f in fileList)
                        {
                            if (f != null && File.Exists(f.ToString()))
                            {
                                files.Add(f.ToString());
                            }
                        }
                    }

                    int count = 0;
                    if (mainContext != null)
                    {
                        mainContext.Send(state =>
                        {
                            count = ExecuteImport(files, addToTimeline, importImages);
                        }, null);
                    }
                    else if (invokeControl.IsHandleCreated)
                    {
                        invokeControl.Invoke(new Action(() =>
                        {
                            count = ExecuteImport(files, addToTimeline, importImages);
                        }));
                    }
                    else
                    {
                        DowPImporterModule.Log("ERROR: mainContext is null and invokeControl handle not created.");
                    }

                    ReportImport(count, files.Count);
                    WriteJsonResponse(res, new { success = true, importedCount = count }, 200);
                    return;
                }

                if (method == "POST" && rawUrl == "/import_subclips")
                {
                    string body = ReadRequestBody(req);
                    var payload = jsonSerializer.Deserialize<Dictionary<string, object>>(body);

                    int count = 0;
                    if (mainContext != null)
                    {
                        mainContext.Send(state =>
                        {
                            count = ExecuteImportSubclips(payload);
                        }, null);
                    }
                    else if (invokeControl.IsHandleCreated)
                    {
                        invokeControl.Invoke(new Action(() =>
                        {
                            count = ExecuteImportSubclips(payload);
                        }));
                    }
                    else
                    {
                        DowPImporterModule.Log("ERROR: mainContext is null and invokeControl handle not created. Cannot import subclips.");
                    }

                    ReportImport(count, 1);
                    WriteJsonResponse(res, new { success = true, subclipsCount = count }, 200);
                    return;
                }

                res.StatusCode = 404;
                WriteJsonResponse(res, new { error = "Not found" }, 404);
            }
            catch (Exception ex)
            {
                res.StatusCode = 500;
                WriteJsonResponse(res, new { error = ex.Message }, 500);
            }
        }

        private void ReportImport(int count, int asked, DowPDockableControl.Did what = DowPDockableControl.Did.Import)
        {
            if (count >= asked && count > 0) myControl.ShowDone(what, true);
            else
            {
                myControl.SetLog(Texts.T("No se pudo importar: {0}", importError ?? "?"), DowPDockableControl.Bad);
                myControl.ShowDone(what, false);
            }
        }

        /// <summary>Lo deja en la carpeta del proyecto elegida en Ajustes. Si VEGAS no quiere, se queda en la raíz.</summary>
        private void PutInBin(Media media)
        {
            try
            {
                string name = PanelConfig.Text("binName", "DowP Imports");
                MediaBin root = myVegas.Project.MediaPool.RootMediaBin, bin = null;
                foreach (IMediaBinNode node in root)
                {
                    if (node is MediaBin found && found.Name == name) bin = found;
                }
                if (bin == null)
                {
                    bin = new MediaBin(myVegas.Project, name);
                    root.Add(bin);
                }
                if (!bin.Contains(media)) bin.Add(media);
            }
            catch (Exception ex)
            {
                DowPImporterModule.Log("PutInBin: " + ex.Message);
            }
        }

        private void PasteClipboard()
        {
            try
            {
                if (myVegas.Project == null) return;
                string project = myVegas.Project.FilePath, folder = PanelConfig.Text("pasteFolder");
                bool unsaved = folder == "" && string.IsNullOrEmpty(project);
                if (folder == "")
                {
                    folder = Path.Combine(unsaved ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "DowP")
                                                  : Path.GetDirectoryName(project), Texts.T("Pegados"));
                }
                PasteReader pasted = PasteReader.Read(folder);
                if (pasted.Problem != null)
                {
                    myControl.SetLog(pasted.Problem, DowPDockableControl.Warn);
                    myControl.ShowDone(DowPDockableControl.Did.Paste, false);
                    return;
                }
                int count = ExecuteImport(pasted.Files, PanelConfig.Flag("pasteTimeline", true), true);
                if (count < pasted.Files.Count) ReportImport(count, pasted.Files.Count, DowPDockableControl.Did.Paste);
                else
                {
                    myControl.ShowDone(DowPDockableControl.Did.Paste, true);
                    if (pasted.SavedImage && unsaved) myControl.SetLog(Texts.T("Pegado. El proyecto aún no está guardado: la imagen está en {0}", folder));
                }
            }
            catch (Exception ex)
            {
                DowPImporterModule.Log("PasteClipboard: " + ex);
                myControl.SetLog(Texts.T("No se pudo pegar: {0}", ex.Message), DowPDockableControl.Bad);
                myControl.ShowDone(DowPDockableControl.Did.Paste, false);
            }
        }

        private int ExecuteImport(List<string> files, bool addToTimeline, bool importImages)
        {
            importError = null;
            if (myVegas.Project == null || files.Count == 0) return 0;

            int imported = 0;
            using (UndoBlock undo = new UndoBlock("Importar medios desde DowP"))
            {
                foreach (string filePath in files)
                {
                    try
                    {
                        string normalizedPath = filePath.Replace('/', '\\');
                        DowPImporterModule.Log($"Adding media to pool: {normalizedPath}");
                        Media media = myVegas.Project.MediaPool.AddMedia(normalizedPath);
                        DowPImporterModule.Log($"Media added. HasVideo: {media.HasVideo()}, HasAudio: {media.HasAudio()}");

                        if (!media.HasVideo() && !media.HasAudio())
                        {
                            DowPImporterModule.Log($"Media streams failed to load (incompatible format). Removing to prevent crash.");
                            myVegas.Project.MediaPool.Remove(media);
                            throw new Exception(Texts.T("VEGAS no reconoce el formato de este archivo."));
                        }
                        PutInBin(media);

                        if (addToTimeline)
                        {
                            bool isImage = IsImageFile(filePath);
                            if (isImage && !importImages)
                            {
                                imported++;
                                continue;
                            }

                            DowPImporterModule.Log($"Inserting media to timeline...");
                            InsertMediaToTimeline(media);
                            DowPImporterModule.Log($"Media inserted to timeline.");
                        }

                        imported++;
                        DowPImporterModule.Log($"Finished importing: {filePath}");
                    }
                    catch (Exception ex)
                    {
                        DowPImporterModule.Log($"Exception in ExecuteImport loop: {ex.Message}\n{ex.StackTrace}");
                        importError = $"{Path.GetFileName(filePath)}: {ex.Message}";
                    }
                }
            }
            return imported;
        }

        private void InsertMediaToTimeline(Media media)
        {
            DowPImporterModule.Log($"InsertMediaToTimeline started.");
            Timecode cursor = myVegas.Transport.CursorPosition;
            Timecode length = media.Length;

            // Por seguridad con imágenes estáticas que reporten longitud <= 0
            if (length.ToMilliseconds() <= 0)
            {
                length = Timecode.FromSeconds(5.0);
            }

            DowPImporterModule.Log($"Cursor: {cursor.ToString()}, Length: {length.ToString()}");

            VideoEvent vEvent = null;
            AudioEvent aEvent = null;

            try {
                // Video / Imagen
                if (media.HasVideo())
                {
                    DowPImporterModule.Log($"Creating/getting video track...");
                    VideoTrack vTrack = GetOrCreateVideoTrack(cursor, length);
                    DowPImporterModule.Log($"Adding video event...");
                    vEvent = vTrack.AddVideoEvent(cursor, length);
                    DowPImporterModule.Log($"Getting video stream...");
                    VideoStream vStream = media.GetVideoStreamByIndex(0);
                    DowPImporterModule.Log($"Adding take to video event...");
                    vEvent.AddTake(vStream);
                    DowPImporterModule.Log($"Take added.");
                }

                // Audio
                if (media.HasAudio())
                {
                    DowPImporterModule.Log($"Creating/getting audio track...");
                    AudioTrack aTrack = GetOrCreateAudioTrack(cursor, length);
                    DowPImporterModule.Log($"Adding audio event...");
                    aEvent = aTrack.AddAudioEvent(cursor, length);
                    DowPImporterModule.Log($"Getting audio stream...");
                    AudioStream aStream = media.GetAudioStreamByIndex(0);
                    DowPImporterModule.Log($"Adding take to audio event...");
                    aEvent.AddTake(aStream);
                    DowPImporterModule.Log($"Take added.");
                }

                // Agrupar evento de video y audio si ambos existen
                if (vEvent != null && aEvent != null)
                {
                    DowPImporterModule.Log($"Grouping events...");
                    TrackEventGroup group = new TrackEventGroup();
                    myVegas.Project.Groups.Add(group);
                    group.Add(vEvent);
                    group.Add(aEvent);
                    DowPImporterModule.Log($"Events grouped.");
                }

                // Avanzar el cursor de reproducción al final del evento importado
                DowPImporterModule.Log($"Updating cursor position...");
                myVegas.UpdateUI();
                myVegas.Transport.CursorPosition = cursor + length;
                DowPImporterModule.Log($"InsertMediaToTimeline finished.");
            } catch (Exception ex) {
                DowPImporterModule.Log($"Exception in InsertMediaToTimeline: {ex.Message}\n{ex.StackTrace}");
                throw;
            }
        }

        private int ExecuteImportSubclips(Dictionary<string, object> payload)
        {
            if (myVegas.Project == null) return 0;
            string filePath = payload.ContainsKey("filePath") ? payload["filePath"]?.ToString() : null;
            if (string.IsNullOrEmpty(filePath) || !File.Exists(filePath)) return 0;

            if (!payload.ContainsKey("subclips") || !(payload["subclips"] is ArrayList subclipsList)) return 0;

            int imported = 0;
            using (UndoBlock undo = new UndoBlock("Importar subclips desde DowP"))
            {
                string normalizedPath = filePath.Replace('/', '\\');
                DowPImporterModule.Log($"Adding media to pool for subclips: {normalizedPath}");
                Media media = myVegas.Project.MediaPool.AddMedia(normalizedPath);
                DowPImporterModule.Log($"Media added. HasVideo: {media.HasVideo()}, HasAudio: {media.HasAudio()}");

                if (!media.HasVideo() && !media.HasAudio())
                {
                    DowPImporterModule.Log($"Media streams failed to load (incompatible format). Removing to prevent crash.");
                    myVegas.Project.MediaPool.Remove(media);
                    throw new Exception(Texts.T("VEGAS no reconoce el formato de este archivo."));
                }
                PutInBin(media);

                foreach (var scObj in subclipsList)
                {
                    if (!(scObj is Dictionary<string, object> sc)) continue;

                    string name = sc.ContainsKey("name") ? sc["name"]?.ToString() : Path.GetFileName(filePath);
                    double inSec = sc.ContainsKey("in") ? Convert.ToDouble(sc["in"]) : 0.0;
                    double outSec = sc.ContainsKey("out") ? Convert.ToDouble(sc["out"]) : 0.0;
                    double durationSec = outSec - inSec;

                    if (durationSec <= 0) continue;

                    DowPImporterModule.Log($"Creating subclip {name}");
                    Subclip subclip = new Subclip(myVegas.Project, normalizedPath, Timecode.FromSeconds(inSec), Timecode.FromSeconds(durationSec), false, name);

                    if (myControl.AddToTimeline)
                    {
                        Timecode cursor = myVegas.Transport.CursorPosition;
                        Timecode length = Timecode.FromSeconds(durationSec);

                        VideoEvent vEvent = null;
                        AudioEvent aEvent = null;

                        try {
                            if (media.HasVideo())
                            {
                                DowPImporterModule.Log($"Creating/getting video track (subclip)...");
                                VideoTrack vTrack = GetOrCreateVideoTrack(cursor, length);
                                DowPImporterModule.Log($"Adding video event (subclip)...");
                                vEvent = vTrack.AddVideoEvent(cursor, length);
                                DowPImporterModule.Log($"Getting video stream (subclip)...");
                                VideoStream vStream = media.GetVideoStreamByIndex(0);
                                DowPImporterModule.Log($"Adding take to video event (subclip)...");
                                Take take = vEvent.AddTake(vStream);
                                take.Offset = Timecode.FromSeconds(inSec);
                                DowPImporterModule.Log($"Take added.");
                            }

                            if (media.HasAudio())
                            {
                                DowPImporterModule.Log($"Creating/getting audio track (subclip)...");
                                AudioTrack aTrack = GetOrCreateAudioTrack(cursor, length);
                                DowPImporterModule.Log($"Adding audio event (subclip)...");
                                aEvent = aTrack.AddAudioEvent(cursor, length);
                                DowPImporterModule.Log($"Getting audio stream (subclip)...");
                                AudioStream aStream = media.GetAudioStreamByIndex(0);
                                DowPImporterModule.Log($"Adding take to audio event (subclip)...");
                                Take take = aEvent.AddTake(aStream);
                                take.Offset = Timecode.FromSeconds(inSec);
                                DowPImporterModule.Log($"Take added.");
                            }

                            if (vEvent != null && aEvent != null)
                            {
                                DowPImporterModule.Log($"Grouping events (subclip)...");
                                TrackEventGroup group = new TrackEventGroup();
                                myVegas.Project.Groups.Add(group);
                                group.Add(vEvent);
                                group.Add(aEvent);
                            }

                            DowPImporterModule.Log($"Updating cursor position (subclip)...");
                            myVegas.UpdateUI();
                            myVegas.Transport.CursorPosition = cursor + length;
                        } catch (Exception ex) {
                            DowPImporterModule.Log($"Exception in subclip timeline insertion: {ex.Message}\n{ex.StackTrace}");
                            throw;
                        }
                    }

                    imported++;
                }
            }
            return imported;
        }

        private bool TrackHasSpace(Track track, Timecode insertStart, Timecode insertLength)
        {
            Timecode insertEnd = insertStart + insertLength;
            foreach (TrackEvent ev in track.Events)
            {
                Timecode evEnd = ev.Start + ev.Length;
                if (ev.Start < insertEnd && evEnd > insertStart)
                {
                    return false;
                }
            }
            return true;
        }

        private VideoTrack GetOrCreateVideoTrack(Timecode insertStart, Timecode insertLength)
        {
            foreach (Track t in myVegas.Project.Tracks)
            {
                if (t.IsVideo() && t.Selected && TrackHasSpace(t, insertStart, insertLength))
                {
                    return (VideoTrack)t;
                }
            }
            foreach (Track t in myVegas.Project.Tracks)
            {
                if (t.IsVideo() && TrackHasSpace(t, insertStart, insertLength))
                {
                    return (VideoTrack)t;
                }
            }
            VideoTrack newTrack = new VideoTrack(myVegas.Project.Tracks.Count, "DowP Video");
            myVegas.Project.Tracks.Add(newTrack);
            return newTrack;
        }

        private AudioTrack GetOrCreateAudioTrack(Timecode insertStart, Timecode insertLength)
        {
            foreach (Track t in myVegas.Project.Tracks)
            {
                if (t.IsAudio() && t.Selected && TrackHasSpace(t, insertStart, insertLength))
                {
                    return (AudioTrack)t;
                }
            }
            foreach (Track t in myVegas.Project.Tracks)
            {
                if (t.IsAudio() && TrackHasSpace(t, insertStart, insertLength))
                {
                    return (AudioTrack)t;
                }
            }
            AudioTrack newTrack = new AudioTrack(myVegas.Project.Tracks.Count, "DowP Audio");
            myVegas.Project.Tracks.Add(newTrack);
            return newTrack;
        }

        private bool IsImageFile(string path)
        {
            string ext = Path.GetExtension(path).ToLowerInvariant();
            return ext == ".jpg" || ext == ".jpeg" || ext == ".png" || ext == ".webp" ||
                   ext == ".bmp" || ext == ".gif" || ext == ".tiff" || ext == ".tif" || ext == ".avif" || ext == ".heic" || ext == ".psd" || ext == ".tga";
        }

        public async void SendSelectionToDowP()
        {
            if (sending) return;
            try
            {
                if (myVegas.Project == null)
                {
                    return;
                }

                List<object> items = new List<object>();

                // 1. Buscar clips seleccionados en la línea de tiempo
                foreach (Track track in myVegas.Project.Tracks)
                {
                    foreach (TrackEvent ev in track.Events)
                    {
                        if (ev.Selected && ev.ActiveTake != null && ev.ActiveTake.Media != null)
                        {
                            string path = ev.ActiveTake.Media.FilePath;
                            double inSec = ev.ActiveTake.Offset.ToMilliseconds() / 1000.0;
                            double outSec = (ev.ActiveTake.Offset + ev.Length).ToMilliseconds() / 1000.0;

                            items.Add(new
                            {
                                path = path,
                                name = ev.ActiveTake.Name ?? Path.GetFileName(path),
                                hasTrim = true,
                                @in = inSec,
                                @out = outSec
                            });
                        }
                    }
                }

                if (items.Count == 0)
                {
                    myControl.SetLog(Texts.T("No hay nada seleccionado en la línea de tiempo."), DowPDockableControl.Warn);
                    myControl.ShowDone(DowPDockableControl.Did.Send, false);
                    return;
                }

                string json = jsonSerializer.Serialize(new
                {
                    items = items,
                    appIdentifier = "vegas"
                });

                sending = true;
                HttpResponseMessage response = await Push(json);
                if (response == null)
                {
                    // DowP está cerrado: se abre y se le entrega en cuanto conteste.
                    if (!myControl.LaunchDowP())
                    {
                        myControl.ShowDone(DowPDockableControl.Did.Send, false);
                        return;
                    }
                    for (DateTime limit = DateTime.Now.AddSeconds(30); response == null && DateTime.Now < limit;)
                    {
                        await Task.Delay(700);
                        response = await Push(json);
                    }
                    if (response == null)
                    {
                        myControl.SetLog(Texts.T("DowP tarda demasiado en abrir. Revisa su ruta en Ajustes."), DowPDockableControl.Bad);
                        myControl.ShowDone(DowPDockableControl.Did.Send, false);
                        return;
                    }
                }

                if (response.IsSuccessStatusCode)
                {
                    myControl.ShowDone(DowPDockableControl.Did.Send, true);
                }
                else
                {
                    myControl.SetLog(Texts.T("No se pudo enviar nada: {0}", (int)response.StatusCode), DowPDockableControl.Bad);
                    myControl.ShowDone(DowPDockableControl.Did.Send, false);
                }
            }
            catch (Exception ex)
            {
                DowPImporterModule.Log("SendSelectionToDowP: " + ex.Message);
                myControl.ShowDone(DowPDockableControl.Did.Send, false);
            }
            finally
            {
                sending = false;
            }
        }

        private bool sending;

        /// <summary>null: nadie contesta.</summary>
        private async Task<HttpResponseMessage> Push(string json)
        {
            try
            {
                return await httpClient.PostAsync($"http://127.0.0.1:{DowPPort}/api/vegas/push", new StringContent(json, Encoding.UTF8, "application/json"));
            }
            catch (HttpRequestException)
            {
                return null;
            }
        }

        public void ToggleLinkDowP() { LinkDowP(new { toggle = true }); }

        private async void LinkDowP(object payload)
        {
            try
            {
                string json = jsonSerializer.Serialize(payload);
                StringContent content = new StringContent(json, Encoding.UTF8, "application/json");
                HttpResponseMessage resp = await httpClient.PostAsync($"http://127.0.0.1:{DowPPort}/api/vegas/link", content);
                if (resp.IsSuccessStatusCode)
                {
                    string respBody = await resp.Content.ReadAsStringAsync();
                    var dict = jsonSerializer.Deserialize<Dictionary<string, object>>(respBody);
                    bool isLinked = dict != null && dict.ContainsKey("isLinked") && Convert.ToBoolean(dict["isLinked"]);
                    myControl.SetLinkedState(true, isLinked);
                }
                else
                {
                    myControl.SetLinkedState(false, false);
                }
            }
            catch
            {
                myControl.SetLinkedState(false, false);
            }
        }

        public async void CheckDowPConnection()
        {
            if (checking) return;
            checking = true;
            try
            {
                HttpResponseMessage resp = await httpClient.GetAsync($"http://127.0.0.1:{DowPPort}/api/vegas/status");
                if (resp.IsSuccessStatusCode)
                {
                    string respBody = await resp.Content.ReadAsStringAsync();
                    var dict = jsonSerializer.Deserialize<Dictionary<string, object>>(respBody);
                    bool isLinked = dict != null && dict.ContainsKey("isLinked") && Convert.ToBoolean(dict["isLinked"]);
                    string active = dict != null && dict.ContainsKey("activeEditor") ? dict["activeEditor"] as string : null;
                    if (dict != null && dict.ContainsKey("path") && dict["path"] is string path && path != PanelConfig.Text("dowpPath")) PanelConfig.Save("dowpPath", path);
                    myControl.SetOutdated(dict != null && dict.ContainsKey("panelVersion") && Convert.ToInt32(dict["panelVersion"]) != PanelVersion);
                    myControl.SetLinkedState(true, isLinked, null, isLinked || string.IsNullOrEmpty(active) ? null : NameOf(active));
                    // Solo al abrir el panel: desvincular a mano se respeta.
                    if (firstContact && string.IsNullOrEmpty(active) && PanelConfig.Flag("autoLink", false)) LinkDowP(new { linked = true });
                    firstContact = false;
                }
                else
                {
                    myControl.SetLinkedState(false, false);
                }
            }
            catch
            {
                myControl.SetLinkedState(false, false);
            }
            finally
            {
                checking = false;
            }
        }

        private static string NameOf(string editor)
        {
            switch (editor)
            {
                case "premiere": return "Premiere";
                case "aftereffects": return "After Effects";
                case "photoshop": return "Photoshop";
                case "davinci": return "DaVinci";
                default: return editor;
            }
        }

        private string ReadRequestBody(HttpListenerRequest req)
        {
            using (var reader = new StreamReader(req.InputStream, req.ContentEncoding))
            {
                return reader.ReadToEnd();
            }
        }

        private void WriteJsonResponse(HttpListenerResponse res, object data, int statusCode)
        {
            res.ContentType = "application/json; charset=utf-8";
            res.StatusCode = statusCode;
            string json = jsonSerializer.Serialize(data);
            byte[] bytes = Encoding.UTF8.GetBytes(json);
            res.ContentLength64 = bytes.Length;
            res.OutputStream.Write(bytes, 0, bytes.Length);
            res.Close();
        }
    }
}
