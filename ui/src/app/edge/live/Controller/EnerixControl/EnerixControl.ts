import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { FlatComponent } from "./flat/flat";
import { ControllerEnerixControlControlHistory } from "./history/enerixControl.module";
import { ModalComponent } from "./modal/modal";
import { ControllerEnerixControlHomeComponent } from "./new-navigation/new-navigation";
import { ControllerEnerixControlSettingsComponent } from "./settings/settings";

@NgModule({
    imports: [
        CommonModule,
        SharedModule,
        ControllerEnerixControlControlHistory,
        ControllerEnerixControlHomeComponent,
        ControllerEnerixControlSettingsComponent,
    ],
    declarations: [FlatComponent, ModalComponent],
    exports: [
        FlatComponent,
        ControllerEnerixControlHomeComponent,
        ControllerEnerixControlSettingsComponent,
        ControllerEnerixControlControlHistory,
    ],
})
export class Controller_EnerixControl {}
