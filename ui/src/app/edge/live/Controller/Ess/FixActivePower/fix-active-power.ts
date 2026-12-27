import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { FlatComponent } from "./flat/flat";
import { ModalComponent } from "./modal/modal";
import { ControllerEssFixActivePowerComponent } from "./new-navigation/new-navigation";

@NgModule({
    imports: [CommonModule, SharedModule, ControllerEssFixActivePowerComponent],
    declarations: [FlatComponent, ModalComponent],
    exports: [FlatComponent, ControllerEssFixActivePowerComponent],
})
export class ControllerEssFixActivePower {}
