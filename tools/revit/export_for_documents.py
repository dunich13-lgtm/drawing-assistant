# Spec 003 (NIN-27 / NIN-29): export what the documents need from the Revit model - run through the Revit MCP bridge
# (revit_execute_python): paste this file's text with PROJECT and DOC_TITLE set. IronPython: no json / collections;
# files are written with .NET. Writes data/<PROJECT>/documents/revit_openings.tsv, revit_walls.tsv, revit_roofs.tsv,
# revit_floors.tsv (lengths in m, areas in m2, the model's coordinates = the EE engine's, in m).
# The bridge's `doc` is the ACTIVE document: the target is picked by title (an unsaved build is "Project1").
from Autodesk.Revit.DB import FilteredElementCollector, BuiltInCategory, BuiltInParameter, Wall, UnitUtils, UnitTypeId
from System.IO import File
from System.Text import Encoding

PROJECT = "benkovski"
DOC_TITLE = "Project1"
BASE = "C:\\Users\\Nino\\Drawing assistant\\data\\" + PROJECT + "\\documents\\revit_"

D = [x for x in doc.Application.Documents if x.Title == DOC_TITLE][0]
m = lambda v: UnitUtils.ConvertFromInternalUnits(v, UnitTypeId.Meters)
m2 = lambda v: UnitUtils.ConvertFromInternalUnits(v, UnitTypeId.SquareMeters)
cm = lambda e: (e.LookupParameter('Comments').AsString() or '') if e.LookupParameter('Comments') else ''

O = ["kind\tid\ttype\tfamily\tlevel\tsrc\tcomments\tx\ty\tfx\tfy"]
for cat, kind in ((BuiltInCategory.OST_Windows, 'window'), (BuiltInCategory.OST_Doors, 'door')):
    for e in FilteredElementCollector(D).OfCategory(cat).WhereElementIsNotElementType():
        t = D.GetElement(e.GetTypeId())
        p = e.Location.Point
        src = e.LookupParameter('EE_SRC_HANDLE')
        lv = D.GetElement(e.LevelId)
        O.append("\t".join([kind, str(e.Id.Value), e.Name, t.FamilyName, lv.Name if lv else '', (src.AsString() if src else '') or '',
                            cm(e), "%.3f" % m(p.X), "%.3f" % m(p.Y), "%.3f" % e.FacingOrientation.X, "%.3f" % e.FacingOrientation.Y]))
W = ["id\tlevel\tcomments\tlength\theight\tarea\tbase_off\tx0\ty0\tx1\ty1\twidth"]
for w in FilteredElementCollector(D).OfClass(Wall):
    c = w.Location.Curve
    p0, p1 = c.GetEndPoint(0), c.GetEndPoint(1)
    hp = w.get_Parameter(BuiltInParameter.WALL_USER_HEIGHT_PARAM)
    ap = w.get_Parameter(BuiltInParameter.HOST_AREA_COMPUTED)
    bo = w.get_Parameter(BuiltInParameter.WALL_BASE_OFFSET)
    lv = D.GetElement(w.LevelId)
    W.append("\t".join([str(w.Id.Value), lv.Name if lv else '', cm(w), "%.3f" % m(c.Length), "%.3f" % (m(hp.AsDouble()) if hp else 0),
                        "%.3f" % (m2(ap.AsDouble()) if ap else 0), "%.3f" % (m(bo.AsDouble()) if bo else 0),
                        "%.3f" % m(p0.X), "%.3f" % m(p0.Y), "%.3f" % m(p1.X), "%.3f" % m(p1.Y), "%.3f" % m(w.Width)]))
R = ["id\tname\tarea\tcomments"]
for r in FilteredElementCollector(D).OfCategory(BuiltInCategory.OST_Roofs).WhereElementIsNotElementType():
    ap = r.get_Parameter(BuiltInParameter.HOST_AREA_COMPUTED)
    R.append("\t".join([str(r.Id.Value), r.Name, "%.3f" % m2(ap.AsDouble()), cm(r)]))
F = ["id\tlevel\tarea\tcomments"]
for f in FilteredElementCollector(D).OfCategory(BuiltInCategory.OST_Floors).WhereElementIsNotElementType():
    ap = f.get_Parameter(BuiltInParameter.HOST_AREA_COMPUTED)
    lv = D.GetElement(f.LevelId)
    F.append("\t".join([str(f.Id.Value), lv.Name if lv else '', "%.3f" % m2(ap.AsDouble()), cm(f)]))
for name, rows in (("openings", O), ("walls", W), ("roofs", R), ("floors", F)):
    File.WriteAllText(BASE + name + ".tsv", "\n".join(rows), Encoding.UTF8)
__output__ = "openings %d, walls %d, roofs %d, floors %d" % (len(O) - 1, len(W) - 1, len(R) - 1, len(F) - 1)
