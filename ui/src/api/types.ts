/** The service's models by their names. All come from the committed contract. */
import type { components } from "./schema";

type Schemas = components["schemas"];

export type Capabilities = Schemas["Capabilities"];
export type Color = Schemas["Color"];
export type ColorMode = Schemas["ColorMode"];
export type Corners = Schemas["Corners"];
export type Device = Schemas["DeviceDescriptor"];
export type DeviceInfo = Schemas["DeviceInfo"];
export type DeviceList = Schemas["DeviceList"];
export type DeviceStatus = Schemas["DeviceStatus"];
export type Document = Schemas["Document"];
export type DocumentPage = Schemas["DocumentPage"];
export type ErrorEnvelope = Schemas["ErrorEnvelope"];
export type Exported = Schemas["Exported"];
export type Job = Schemas["JobRecord"];
export type JobState = Schemas["JobState"];
export type OutputSettings = Schemas["OutputSettings"];
export type PageRecord = Schemas["PageRecord"];
export type Photo = Schemas["Photo"];
export type Preset = Schemas["Preset"];
export type PresetInfo = Schemas["PresetInfo"];
export type Problem = Schemas["Problem"];
export type ProfileReport = Schemas["ProfileReport"];
export type Recipe = Schemas["Recipe"];
export type Region = Schemas["Region"];
export type Resolution = Schemas["Resolution"];
export type Resolved = Schemas["Resolved"];
export type ScanRequest = Schemas["ScanRequest"];
export type Source = Schemas["SourceCapabilities"];
export type StageInfo = Schemas["StageInfo"];
export type StageReport = Schemas["StageReport"];
export type Unresolvable = Schemas["Unresolvable"];
export type Workflow = Schemas["WorkflowInfo"];

export type Option = Schemas["NumberOption"] | Schemas["BoolOption"] | Schemas["ChoiceOption"];
export type OptionValue = boolean | number | string;
/** A stage with its parameters, whatever they are: the stage catalogue describes them. */
export type Stage = { stage: string; enabled?: boolean } & Record<string, unknown>;
