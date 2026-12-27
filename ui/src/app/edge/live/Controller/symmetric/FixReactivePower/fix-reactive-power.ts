import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { ControllerEssFixReactivePowerComponent } from "./new-navigation/new-navigation";

@NgModule({
    imports: [CommonModule, SharedModule, ControllerEssFixReactivePowerComponent],
    exports: [ControllerEssFixReactivePowerComponent],
})
export class ControllerEssFixActivePower {}
